import os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from ptydrive import drive
root = tempfile.mkdtemp()
env = {"PYTHONPATH": f"{HERE}/../n-bots:{HERE}/../n-ui", "NBOTS_NO_SUDO": "1", "NBOTS_ROOT": root, "NO_COLOR": "1"}
for cols in (120, 50):
    r = drive([sys.executable, "-m", "nbots"], ["\x1b"], env=env, cols=cols)
    txt = r if isinstance(r, str) else str(r)
    for w in ("Сторож", "n.music", "northling"):
        assert w in txt, (cols, w, txt[-600:])
    print("ok", cols)
screen, status, _ = drive([sys.executable, "-m", "nbots"], ["c"], env=env, cols=100)
assert "токен" in screen.lower(), screen[-500:]
print("wizard ok")
