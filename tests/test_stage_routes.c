/* Build with cc -std=c11 -Wall -Werror tests/test_stage_routes.c and run without game data.
 * An optional stages.bin and main.reloc.bin exercise the builder against a local backup. */
#include "../runtime/ps5/stage_routes.h"
#include <assert.h>
#include <stdlib.h>
static SsuStageRow table[SSU_STAGE_ROWS], copy[SSU_STAGE_ROWS];
static SsuStageRoutes routes;
static const SsuStageRoute rows[] = {
    {11,101,{201,202,203,204,205,206}},
    {11,102,{207,0,209,210,211,212}},
    {12,101,{213,0,0,0,0,0}},
};
static int parse(const void *buf, size_t n) {
    FILE *f = tmpfile();
    assert(f);
    fwrite("SSUSTG01",1,8,f);
    fwrite(buf,1,n,f);
    rewind(f);
    int result = ssu_stage_read(&routes, f, table);
    fclose(f);
    return result;
}
int main(int argc, char **argv) {
    for (unsigned i=0; i<SSU_STAGE_ROWS; ++i)
        table[i]=(SsuStageRow){i,i/3,i%3,i+100,{1,2,3,4,5,6}};
    memcpy(copy,table,sizeof copy);
    assert(!parse(rows,0));
    assert(!parse(rows,sizeof rows - 1));
    SsuStageRoute invalid[2]={rows[0],rows[0]};
    assert(!parse(invalid,sizeof invalid));
    invalid[1].place = 5555;
    assert(!parse(invalid,sizeof invalid));
    invalid[1]=rows[1];
    invalid[1].files[2] = 1ULL << 40;
    assert(!parse(invalid,sizeof invalid));
    assert(!routes.count && !memcmp(copy,table,sizeof table));
    assert(parse(rows,sizeof rows) && routes.count==3);
    ssu_stage_pick(&routes,0,0x690000000000000bULL);
    ssu_stage_pick(&routes,1,12);
    ssu_stage_pick(&routes,3,11);
    assert(!ssu_stage_load(&routes,table,0,364));
    assert(!ssu_stage_load(&routes,table,3,1));
    assert(!ssu_stage_load(&routes,table,0,3));
    assert(ssu_stage_load(&routes,table,0,1)==1 && table[1].files[5]==206);
    assert(!ssu_stage_load(&routes,table,0,1));
    assert(ssu_stage_load(&routes,table,0,2)==1 && table[2].files[1]==2);
    assert(ssu_stage_load(&routes,table,1,1)==1 && table[1].files[0]==213 && table[1].files[5]==6);
    assert(ssu_stage_load(&routes,table,2,2)==-1);
    ssu_stage_pick(&routes,1,42);
    assert(ssu_stage_load(&routes,table,1,1)==-1);
    assert(!memcmp(copy,table,sizeof table));
    puts("PASS routing, forms, bounds, duplicates, inheritance and restoration");
    if (argc==3) {
        FILE *file=fopen(argv[2],"rb");
        assert(file && !fseek(file,SSU_STAGE_TABLE,SEEK_SET));
        assert(fread(table, sizeof table, 1,file)==1);
        fclose(file);
        file=fopen(argv[1],"rb");
        assert(file && ssu_stage_read(&routes,file,table));
        fclose(file);
        memcpy(copy,table,sizeof table);
        for (unsigned i=0; i<routes.count; ++i) {
            unsigned k=routes.original[i].index;
            ssu_stage_pick(&routes,0,routes.entries[i].ui);
            assert(ssu_stage_load(&routes,table,0,k)==1);
            for(unsigned n=0; n<6; ++n) {
                uint64_t h=routes.entries[i].files[n];
                assert(table[k].files[n]==(h?h:copy[k].files[n]));
            }
            ssu_stage_pick(&routes,0,0);
            assert(ssu_stage_load(&routes,table,0,k)==-1 && !memcmp(table,copy,sizeof table));
            printf("PASS UI %llx row %u form %u, restored all %d rows\n",
                   (unsigned long long)routes.entries[i].ui,k,(unsigned)table[k].form,SSU_STAGE_ROWS);
        }
    }
    return 0;
}
