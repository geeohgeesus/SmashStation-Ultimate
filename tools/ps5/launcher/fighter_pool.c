/* Translate independent roster modules ahead of the serial linker. A worker
 * gets a private CPython 3.12 interpreter, never the setup thread's objects,
 * file handles, profile, compiler or native game API. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <marshal.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

#define LIFT_TICKET "ssu.fighter.lift"
#define MAX_LIFTS 5
#define MIB (1024u * 1024u)

extern int ssu_lift_io(void);
typedef struct {
    PyThreadState *owner;
    pthread_t thread;
    int running, done;
    char *request, *reply;
    Py_ssize_t request_len, reply_len;
} Lift;

/* Only the parent manages the interpreter lifetime and this counter. */
static unsigned active;
static pthread_mutex_t lift_mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t lift_finished = PTHREAD_COND_INITIALIZER;

static void mark_done(Lift *j) {
    pthread_mutex_lock(&lift_mutex);
    j->done = 1;
    pthread_cond_signal(&lift_finished);
    pthread_mutex_unlock(&lift_mutex);
}

/* Only unpack packets made by this process with PyMarshal_WriteObjectToString.
 * The game input is one opaque bytes field, never a serialized Python object. */
static char *pack(PyObject *value, Py_ssize_t *len, Py_ssize_t limit) {
    PyObject *data = PyMarshal_WriteObjectToString(value, Py_MARSHAL_VERSION);
    if (!data) return NULL;
    *len = PyBytes_GET_SIZE(data);
    char *copy = NULL;
    if (*len <= 0 || *len > limit) {
        PyErr_SetString(PyExc_RuntimeError, "Fighter preparation exceeded the memory budget");
    } else {
        copy = malloc((size_t)*len);
        if (copy) memcpy(copy, PyBytes_AS_STRING(data), (size_t)*len);
        else PyErr_NoMemory();
    }
    Py_DECREF(data);
    return copy;
}

static void *lift_thread(void *opaque) {
    Lift *j = opaque;
    PyThreadState *ts = PyThreadState_New(PyThreadState_GetInterpreter(j->owner));
    if (!ts) { mark_done(j); return NULL; }
    PyEval_AcquireThread(ts);
    PyObject *mod = ssu_lift_io() == 0 ? PyImport_ImportModule("fighter_build") : NULL;
    PyObject *fn = mod ? PyObject_GetAttrString(mod, "prepare_fighter") : NULL;
    PyObject *args = fn ? PyMarshal_ReadObjectFromString(j->request, j->request_len) : NULL;
    PyObject *result = args ? PyObject_CallObject(fn, args) : NULL;
    if (result) j->reply = pack(result, &j->reply_len, 64*MIB);
    Py_XDECREF(result);
    Py_XDECREF(args);
    Py_XDECREF(fn);
    Py_XDECREF(mod);
    /* Parent retries normally, with its original diagnostics and validation. */
    PyErr_Clear();
    PyThreadState_Clear(ts);
    PyThreadState_DeleteCurrent();
    mark_done(j);
    return NULL;
}

static void stop(Lift *j) {
    if (j->running) {
        Py_BEGIN_ALLOW_THREADS
        pthread_join(j->thread, NULL);
        Py_END_ALLOW_THREADS
        j->running = 0;
    }
    if (j->owner) {
        PyThreadState *parent = PyThreadState_Swap(j->owner);
        Py_EndInterpreter(j->owner);
        PyThreadState_Swap(parent);
        j->owner = NULL;
        --active;
    }
    free(j->request);
    j->request = NULL;
}

static void drop_lift(PyObject *ticket) {
    Lift *j = PyCapsule_GetPointer(ticket, LIFT_TICKET);
    if (!j) return;
    stop(j);
    free(j->reply);
    free(j);
}

PyObject *ssu_submit_lift(PyObject *self, PyObject *args) {
    const char *name;
    PyObject *raw, *imports;
    unsigned long long base;
    if (!PyArg_ParseTuple(args, "sO!KO!", &name, &PyBytes_Type, &raw, &base,
                          &PyDict_Type, &imports)) return NULL;
    if (active >= MAX_LIFTS || PyBytes_GET_SIZE(raw) > 4*MIB ||
        strncmp(name, "lua2cpp_", 8) != 0)
        return PyErr_Format(PyExc_RuntimeError, "Fighter preparation window full or invalid");
    Lift *j = calloc(1, sizeof(*j));
    if (!j) return PyErr_NoMemory();
    j->request = pack(args, &j->request_len, 8*MIB);
    if (!j->request) { free(j); return NULL; }
    const PyInterpreterConfig cfg = _PyInterpreterConfig_INIT;
    PyThreadState *parent = PyThreadState_Get();
    PyStatus status = Py_NewInterpreterFromConfig(&j->owner, &cfg);
    PyThreadState_Swap(parent);
    if (PyStatus_Exception(status) || !j->owner) {
        free(j->request);
        free(j);
        PyErr_Clear();
        return PyErr_Format(PyExc_RuntimeError, "Cannot create a fighter interpreter");
    }
    ++active;
    pthread_attr_t attr;
    if (!pthread_attr_init(&attr)) {
        if (!pthread_attr_setstacksize(&attr, 16u*MIB) &&
            !pthread_create(&j->thread, &attr, lift_thread, j))
            j->running = 1;
        pthread_attr_destroy(&attr);
    }
    PyObject *ticket = j->running ? PyCapsule_New(j, LIFT_TICKET, drop_lift) : NULL;
    if (!ticket) {
        stop(j);
        free(j->reply);
        free(j);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_RuntimeError, "Cannot start fighter worker");
    }
    return ticket;
}

PyObject *ssu_finish_lift(PyObject *self, PyObject *ticket) {
    Lift *j = PyCapsule_GetPointer(ticket, LIFT_TICKET);
    if (!j) return NULL;
    if (!j->owner) return PyErr_Format(PyExc_ValueError, "Fighter already collected");
    stop(j);
    if (!j->reply) return PyErr_Format(PyExc_RuntimeError, "Fighter preparation failed");
    PyObject *result = PyMarshal_ReadObjectFromString(j->reply, j->reply_len);
    free(j->reply);
    j->reply = NULL;
    return result;
}

/* One collector owns the capsules and passes all outstanding workers.
 * No Python objects are accessed while waiting. Keep finish_lift as the
 * sole join, interpreter cleanup and result publication path. */
PyObject *ssu_next_lift(PyObject *self, PyObject *args) {
    PyObject *tickets;
    int wait;
    if (!PyArg_ParseTuple(args, "O!p", &PyTuple_Type, &tickets, &wait)) return NULL;
    Py_ssize_t count = PyTuple_GET_SIZE(tickets);
    if (count < 1 || count > MAX_LIFTS)
        return PyErr_Format(PyExc_ValueError, "Invalid fighter wait set");
    Lift *jobs[MAX_LIFTS];
    for (Py_ssize_t i=0; i<count; ++i) {
        jobs[i] = PyCapsule_GetPointer(PyTuple_GET_ITEM(tickets,i), LIFT_TICKET);
        if (!jobs[i]) return NULL;
        if (!jobs[i]->owner) return PyErr_Format(PyExc_ValueError, "Fighter already collected");
    }
    int picked = -1;
    Py_BEGIN_ALLOW_THREADS
    pthread_mutex_lock(&lift_mutex);
    for (;;) {
        for (int i=0; i<count; ++i) {
            if (jobs[i]->done) { picked = i; break; }
        }
        if (picked >= 0 || !wait) break;
        pthread_cond_wait(&lift_finished, &lift_mutex);
    }
    pthread_mutex_unlock(&lift_mutex);
    Py_END_ALLOW_THREADS
    return PyLong_FromLong(picked);
}
