"""後台自動掛上 CONSOLE_PAGE_PACKAGES 底下每個子套件的 urls.py。

新業務模組只要在 pages/<模組>/urls.py 寫 PREFIX 和 urlpatterns，view 宣告 required_perm 與 menu，
選單、權限矩陣、system check 就都看得到，不用改後台的 URL 設定或選單模板。
"""

from __future__ import annotations

import pkgutil
from importlib import import_module, util

from django.conf import settings
from django.urls import include, path


def page_urlpatterns():
    patterns = []
    for package_name in settings.CONSOLE_PAGE_PACKAGES:
        package = import_module(package_name)
        for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
            if not info.ispkg:
                continue
            module_name = f"{package_name}.{info.name}.urls"
            if util.find_spec(module_name) is None:
                continue
            module = import_module(module_name)
            prefix = getattr(module, "PREFIX", f"{info.name}/")
            patterns.append(path(prefix, include(module)))
    # 長的前綴先比對，避免 settings/ 吃掉 settings/people/
    patterns.sort(key=lambda p: -len(str(p.pattern)))
    return patterns
