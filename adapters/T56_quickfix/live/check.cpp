// T56 live check: QuickFIX C++ parses each drop-copy line (SOH or '|'), checks BodyLength and CheckSum, validates
// the message against the FIX 4.4 data dictionary and prints what QuickFIX serializes back, '|' for SOH.
#include <quickfix/DataDictionary.h>
#include <quickfix/Message.h>

#include <iostream>
#include <string>

int main() {
  FIX::DataDictionary dd("/usr/local/share/quickfix/FIX44.xml");
  std::string line;
  int n = 0;
  while (std::getline(std::cin, line)) {
    if (line.empty()) continue;
    for (auto &c : line) if (c == '|') c = '\x01';
    try {
      FIX::Message m(line, dd, true);
      dd.validate(m);
      std::string s = m.toString();
      for (auto &c : s) if (c == '\x01') c = '|';
      std::cout << "MSG " << s << "\n";
      ++n;
    } catch (std::exception &e) {
      std::cout << "REJECT " << e.what() << "\n";
    }
  }
  std::cerr << n << " messages parsed\n";
  return 0;
}
