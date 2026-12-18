#include "fixparse.h"
int quote_mid(const char *bid, const char *ask) { return (fix_parse_price(bid) + fix_parse_price(ask)) / 2; }
