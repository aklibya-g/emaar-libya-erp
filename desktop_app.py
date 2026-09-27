import sys
import os
import threading
import time
import subprocess
import webbrowser

os.chdir(r"E:\EmarrCoSys")
sys.path.insert(0, r"E:\EmarrCoSys")

from src.web.app import create_app

app = create_app()


def run_flask():
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)


def open_browser():
    time.sleep(3)
    webbrowser.open("http://127.0.0.1:5000/")


if __name__ == "__main__":
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    browser_thread = threading.Thread(target=open_browser, daemon=True)
    browser_thread.start()

    try:
        import webview

        webview.create_window(
            "إعمار ليبيا - نظام إدارة الموارد",
            "http://127.0.0.1:5000/",
            width=1400,
            height=900,
            min_size=(1024, 768),
        )
        webview.start()
    except ImportError:
        print("pywebview غير مثبت. يتم فتح المتصفح الافتراضي...")
        browser_thread.join()
        flask_thread.join()