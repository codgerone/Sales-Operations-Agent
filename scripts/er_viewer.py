"""把 Mermaid ER 文件嵌入查看器模板，生成可悬停高亮、可缩放的网页。

用法：python scripts/er_viewer.py docs/business-model.mmd docs/business-model.html
页面从 CDN 加载 Mermaid 与 ELK 布局，查看时需要联网。
"""

import json
import pathlib
import sys

here = pathlib.Path(__file__).parent
src = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
tpl = (here / "er_viewer_template.html").read_text(encoding="utf-8")
# </script> 不能出现在内联脚本的字符串里
embedded = json.dumps(src, ensure_ascii=False).replace("</", "<\\/")
out = pathlib.Path(sys.argv[2])
out.write_text(tpl.replace("__SRC__", embedded), encoding="utf-8")
print(out)
