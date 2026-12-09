"""生成代码表数据：ISO 3166-1 国家、ISO 4217 币种，写入 migrations/data/。

英文名与代码取自 pycountry（ISO 官方清单），中文名取自 babel 的 CLDR 简体中文数据。
两个库只用于生成数据，不是项目依赖：

    uv run --no-project --with pycountry --with babel python scripts/gen_iso_codes.py

生成的 CSV 随迁移提交；迁移只读 CSV，不依赖这两个库。
"""

import csv
import pathlib

import babel
import pycountry
from babel import Locale

OUT = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "data"

# CLDR 尚无中文名的币种，手工补充。
CURRENCY_ZH_FALLBACK = {"XAD": "阿拉伯记账第纳尔"}


def main() -> None:
    zh = Locale("zh", script="Hans")
    OUT.mkdir(parents=True, exist_ok=True)

    countries = sorted(pycountry.countries, key=lambda c: c.alpha_3)
    with (OUT / "iso3166_countries.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["code", "name_zh", "name_en"])
        for c in countries:
            w.writerow([c.alpha_3, zh.territories[c.alpha_2], c.name])

    currencies = sorted(pycountry.currencies, key=lambda c: c.alpha_3)
    with (OUT / "iso4217_currencies.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["code", "name_zh"])
        for c in currencies:
            name = zh.currencies.get(c.alpha_3) or CURRENCY_ZH_FALLBACK[c.alpha_3]
            w.writerow([c.alpha_3, name])

    print(f"pycountry {pycountry.__version__}, babel {babel.__version__}")
    print(f"{len(countries)} countries, {len(currencies)} currencies -> {OUT}")


if __name__ == "__main__":
    main()
