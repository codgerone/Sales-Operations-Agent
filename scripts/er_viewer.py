"""把 Mermaid ER 文件嵌入查看器模板，生成可悬停高亮、可缩放的网页。

用法：python scripts/er_viewer.py <ER 文件> <输出网页> [页面标题，默认"业务模型 ER 图"]
  python scripts/er_viewer.py docs/business-model.mmd docs/business-model.html
  python scripts/er_viewer.py docs/system-model.mmd docs/system-model.html "系统表 ER 图"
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
if len(sys.argv) > 3:
    tpl = tpl.replace("业务模型 ER 图", sys.argv[3])
out = pathlib.Path(sys.argv[2])
out.write_text(tpl.replace("__SRC__", embedded), encoding="utf-8")
print(out)
