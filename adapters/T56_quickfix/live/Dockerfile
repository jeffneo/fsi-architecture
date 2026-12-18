# T56 live check image: QuickFIX C++ 1.15.1 (Debian trixie's libquickfix 1.15.1+dfsg) and a small checker that parses
# and validates each drop-copy message with QuickFIX's FIX 4.4 data dictionary (taken from the quickfix 1.15.1 sdist,
# spec/FIX44.xml). The quickfix Python binding is not used: its SWIG wrapper does not build here (arm64; see the
# contract's live note).
FROM python:3.12.16-slim-trixie
RUN apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends g++ libquickfix-dev=1.15.1+dfsg-4.3 >/dev/null \
 && rm -rf /var/lib/apt/lists/*
RUN pip download -q --no-deps --no-binary :all: quickfix==1.15.1 -d /tmp/qf \
 && mkdir -p /usr/local/share/quickfix \
 && tar xzf /tmp/qf/quickfix-1.15.1.tar.gz -C /tmp/qf quickfix-1.15.1/spec/FIX44.xml \
 && cp /tmp/qf/quickfix-1.15.1/spec/FIX44.xml /usr/local/share/quickfix/ && rm -rf /tmp/qf
COPY check.cpp /opt/t56/check.cpp
RUN g++ -O1 -std=c++11 -Wno-deprecated -o /opt/t56/check /opt/t56/check.cpp -lquickfix
CMD ["sleep", "infinity"]
