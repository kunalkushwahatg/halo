#!/usr/bin/env bash
# Full state reset for the WebGoat target.
#
# Everything an episode can write lives inside the container filesystem:
#   . the embedded HSQLDB at /home/webgoat/.webgoat-2023.8 (webgoat.script,
#     webgoat.log, webgoat.lck) -- registered users, per-user lesson trackers,
#     the shared review board, tool_output, challenge attempts, and the
#     scoreboard all live there;
#   . lesson working directories generated at boot (/home/webgoat/.webgoat-2023.8/
#     PathTraversal/**, ClientSideFiltering/**, path-traversal-secret.jpg).
# There is no volume and no sidecar database, so deleting the container throws
# all of it away and the image's own boot state comes back. up.sh then re-registers
# the disposable accounts and re-asserts the seed (employees rows, review board,
# IDOR creds, answer-key service), including an explicit "no <script> on the
# review board" check, so a reset is verified rather than assumed.
set -e
cd "$(dirname "$0")"
./up.sh
