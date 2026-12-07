# Flag for Clover: tor-hidden-service folder

The robin-safe container must never mount a `tor-hidden-service` folder (or any Tor `HiddenServiceDir`).
`prove_isolation.py` fails if one is mounted, and `./lc darkweb` then refuses to run.

**Please move the existing `tor-hidden-service` folder into a backup location. Do not delete it.**
LeadChain has not touched it (the Mac is not reachable from the build container).
