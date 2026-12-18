/* synthetic FIX parsing helper, archived into libfixparse.a and linked statically */
#include "fixparse.h"
int fix_parse_price(const char *msg) { int v = 0; while (*msg >= '0' && *msg <= '9') v = v * 10 + (*msg++ - '0'); return v; }
