import os

# Debian/Ubuntu keep e2fsprogs in /usr/sbin, which is not on a normal user's PATH.
for _d in ("/usr/sbin", "/sbin"):
    if _d not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + _d
