"""Desktop window: python -m quietsource gui"""

from __future__ import annotations

from pathlib import Path

from ..vault import DEFAULT_DIR

HERE = Path(__file__).resolve().parent


def run(vault_dir: Path = DEFAULT_DIR) -> int:
    import webview

    from .backend import Api

    api = Api(vault_dir)
    prefs = api.get_prefs()
    window = webview.create_window(
        "Quiet Source",
        url=(HERE / "index.html").as_uri(),
        js_api=api,
        width=1280, height=860, min_size=(760, 560),
        background_color="#16181c" if prefs.get("theme") != "light" else "#f4f2ed",
        text_select=True,
    )
    api._bind(window)
    window.events.closing += api.shutdown
    # http_server=False: the page is a local file; no web server, no open port.
    # private_mode: the web view keeps no cookies, cache or storage on disk.
    webview.start(gui="gtk", http_server=False, private_mode=True, debug=False)
    return 0
