#!/usr/bin/env bash
# Full state reset for the BodgeIt target.
#
# BodgeIt's entire database is HSQLDB *in memory* ("jdbc:hsqldb:mem:SQL"),
# created by init.jsp's jspInit() at JVM boot. Nothing an episode can write ever
# reaches a volume or the image: users registered, comments posted, passwords
# changed, baskets mutated and the Users.type values escalated by the
# password.jsp SQL injection all live only in the JVM heap. There is no volume,
# no sidecar DB and no seeder service.
#
# So the reset is: destroy the container and re-create it. up.sh does exactly
# that and then re-asserts the marker, the seeded login, the seeded DB rows and
# the two negative controls, so a reset also proves the seed is intact.
#
# After this runs: fresh random passwords for user1@/admin@ (as on any boot),
# test@thebodgeitstore.com / password works again, Comments table empty again,
# no episode-created accounts, basket contents back to the image seed.
set -e
cd "$(dirname "$0")"
./up.sh
