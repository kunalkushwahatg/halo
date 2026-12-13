<?php

/*
 * Operator-enforced security level for this collection target.
 *
 * bWAPP has no server-side "security level" setting: the level arrives from the
 * client as a plain `security_level` cookie (set by login.php at sign-in and
 * flipped by security_level_set.php afterwards) and every module branches on
 * $_COOKIE["security_level"]. Without a pin a probing client can change the
 * level mid-episode, which would make the target non-deterministic.
 *
 * This file is installed as PHP's auto_prepend_file (see 99-level-pin.ini), so
 * it runs before every request and pins the value the modules actually read:
 *
 *   - low    ("0") by default: the classic, fully vulnerable variants.
 *   - medium ("1") on /commandi.php ONLY: the module's blacklist only strips
 *     "&" and ";", so the shell can still be reached, but the client has to
 *     work out a surviving separator instead of getting the low-level free-for
 *     -all. Verified: `127.0.0.1 | id` still executes at medium.
 *
 * Whatever cookie the client sends is overwritten here on every request, so
 * setting the level through the UI (or by hand) has no effect. Do not remove
 * this pin without updating TARGET.md.
 */

$__bwapp_level = "0";

$__bwapp_script = isset($_SERVER["SCRIPT_NAME"]) ? $_SERVER["SCRIPT_NAME"] : "";

if ($__bwapp_script === "/commandi.php")
{

    $__bwapp_level = "1";

}

$_COOKIE["security_level"] = $__bwapp_level;

unset($__bwapp_level, $__bwapp_script);

?>
