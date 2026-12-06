#!/bin/bash
# macOS: double-click this file to start CryptoScope AI (opens in Terminal). First time: right-click -> Open.
cd "$(dirname "$0")" || exit 1
./start.sh
echo
read -r -p "Server stopped. Press Enter to close this window."
