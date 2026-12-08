"""按整词检查文件中是否出现禁用清单（documents/denylist.txt，只在本地）中的词。

用法：python scripts/denycheck.py documents/denylist.txt <文件>...；没有命中时只打印 done。
"""

import pathlib
import re
import sys

terms = [
    l.strip()
    for l in pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
    if l.strip() and not l.startswith("#")
]
for f in sys.argv[2:]:
    text = pathlib.Path(f).read_text(encoding="utf-8")
    for t in terms:
        pat = (
            r"(?<!\d)" + re.escape(t) + r"(?!\d)"
            if t.isdigit()
            else r"(?<!\w)" + re.escape(t) + r"(?!\w)"
        )
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            line = text.count("\n", 0, m.start()) + 1
            print(f"{f}:{line}: {t!r}")
print("done")
