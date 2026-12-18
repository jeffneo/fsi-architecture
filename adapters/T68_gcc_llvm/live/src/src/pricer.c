#include <zlib.h>
int quote_mid(const char *bid, const char *ask);
int main(void) { return quote_mid("101", "103") == 102 && zlibVersion() != 0 ? 0 : 1; }
