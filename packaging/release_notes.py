"""Prints the CHANGELOG.md section for a version, plus download instructions (used by the release workflow)."""
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
version = sys.argv[1]
changelog = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
m = re.search(rf"^## \[?v?{re.escape(version)}\]?.*?$(.*?)(?=^## |\Z)", changelog, re.M | re.S)
body = m.group(1).strip() if m else "See CHANGELOG.md."
print(f"""{body}

---

### Download
- **MyFlow-Setup.exe**: installer (recommended). No admin rights needed.
- **MyFlow-Portable.zip**: no install. Unzip anywhere and run `MyFlow.exe`.

Windows may show "Windows protected your PC" because the app isn't code-signed yet. Click **More info, then Run anyway**.
On first start MyFlow downloads the speech model (and NVIDIA GPU libraries if you have an NVIDIA card). That's a one-time download.
""")
