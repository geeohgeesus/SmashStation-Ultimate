/* IPv4 resolution for OpenSmash's TCP/UDP clients using the console's configured DNS. */
#include <sys/socket.h>
#include <arpa/inet.h>
#include <errno.h>
#include <netdb.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int sceNetInit(void);
int sceNetPoolCreate(const char *, int, int);
int sceNetResolverCreate(const char *, int, int);
int sceNetResolverDestroy(int);
int sceNetResolverStartNtoa(int, const char *, struct in_addr *, int, int, int);

static pthread_mutex_t net_lock = PTHREAD_MUTEX_INITIALIZER;
static int resolver_pool = -1;
static unsigned resolver_id;

static int lookup(const char *name, struct in_addr *address) {
    char label[32];
    pthread_mutex_lock(&net_lock);
    if (resolver_pool < 0) {
        sceNetInit();
        resolver_pool = sceNetPoolCreate("OpenSmash DNS", 256*1024, 0);
    }
    int pool = resolver_pool;
    snprintf(label, sizeof(label), "OpenSmash DNS %u", ++resolver_id);
    pthread_mutex_unlock(&net_lock);
    if (pool < 0) return EAI_AGAIN;
    int handle = sceNetResolverCreate(label, pool, 0);
    if (handle < 0) return EAI_AGAIN;
    int rc = sceNetResolverStartNtoa(handle, name, address, 2*1000000, 1, 0);
    sceNetResolverDestroy(handle);
    return rc < 0 ? EAI_NONAME : 0;
}

void opensmash_freeaddrinfo(struct addrinfo *entry) {
    while (entry) {
        struct addrinfo *next = entry->ai_next;
        free(entry->ai_canonname);
        free(entry->ai_addr);
        free(entry);
        entry = next;
    }
}

int opensmash_getaddrinfo(const char *node, const char *service, const struct addrinfo *hints,
                          struct addrinfo **result) {
    *result = NULL;
    if (hints && hints->ai_family != AF_UNSPEC && hints->ai_family != AF_INET) return EAI_FAMILY;
    if (!node && !service) return EAI_NONAME;
    unsigned long port = 0;
    if (service && *service) {
        char *end = NULL;
        if (!strcmp(service, "http")) port = 80;
        else if (!strcmp(service, "https")) port = 443;
        else {
            port = strtoul(service, &end, 10);
            if (end == service || *end || port > 65535) return EAI_SERVICE;
        }
    }
    struct sockaddr_in address = {0};
    address.sin_len = sizeof(address);
    address.sin_family = AF_INET;
    address.sin_port = htons((uint16_t)port);
    if (!node) address.sin_addr.s_addr = htonl(hints && (hints->ai_flags & AI_PASSIVE) ? INADDR_ANY : INADDR_LOOPBACK);
    else if (inet_pton(AF_INET, node, &address.sin_addr) != 1) {
        if (hints && hints->ai_flags & AI_NUMERICHOST) return EAI_NONAME;
        int rc = lookup(node, &address.sin_addr);
        if (rc) return rc;
    }
    struct addrinfo *entry = calloc(1, sizeof(*entry));
    if (!entry) return EAI_MEMORY;
    entry->ai_addr = malloc(sizeof(address));
    if (hints && (hints->ai_flags & AI_CANONNAME) && node) entry->ai_canonname = strdup(node);
    if (!entry->ai_addr || (hints && (hints->ai_flags & AI_CANONNAME) && node && !entry->ai_canonname)) {
        opensmash_freeaddrinfo(entry);
        return EAI_MEMORY;
    }
    memcpy(entry->ai_addr, &address, sizeof(address));
    entry->ai_addrlen = sizeof(address);
    entry->ai_family = AF_INET;
    entry->ai_socktype = hints ? hints->ai_socktype : 0;
    entry->ai_protocol = hints ? hints->ai_protocol : 0;
    *result = entry;
    return 0;
}
