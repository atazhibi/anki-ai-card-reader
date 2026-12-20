#!/bin/sh
# Builds dist/ai_card_reader.ankiaddon, the file to upload to AnkiWeb or to install with
# Tools > Add-ons > Install from file. Settings (meta.json), personal data and tests stay out.
set -e
cd "$(dirname "$0")/ai_card_reader"
mkdir -p ../dist
rm -f ../dist/ai_card_reader.ankiaddon
zip -r -q -X ../dist/ai_card_reader.ankiaddon . \
    -x "meta.json" -x "*__pycache__*" -x "*.DS_Store" -x "tests/*" -x "user_files/*"
zip -q -X ../dist/ai_card_reader.ankiaddon user_files/README.txt
unzip -l ../dist/ai_card_reader.ankiaddon | tail -1
