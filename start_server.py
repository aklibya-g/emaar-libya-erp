import io
import os
import sys

os.environ['FLASK_APP'] = 'src.web.app:create_app'
os.chdir('E:/EmarrCoSys')

# v2.66: keep a copy of stderr (Werkzeug/Flask tracebacks) in a gitignored log
# so 500s can be diagnosed after the fact. Console output is preserved.
_LOG_PATH = os.path.join('data', 'server_live_err.txt')
try:
    _log = open(_LOG_PATH, 'a', buffering=1, encoding='utf-8', errors='replace')
    _log.write('\n===== server start %s =====\n' % __import__('datetime').datetime.now().isoformat(timespec='seconds'))

    class _Tee(io.TextIOBase):
        def __init__(self, *streams):
            self._streams = streams

        def write(self, text):
            for s in self._streams:
                try:
                    s.write(text)
                except Exception:
                    pass
            return len(text)

        def flush(self):
            for s in self._streams:
                try:
                    s.flush()
                except Exception:
                    pass

    sys.stderr = _Tee(sys.__stderr__, _log)
except Exception:
    pass

from src.web.app import create_app
app = create_app()
app.run(host='127.0.0.1', port=5000, debug=False)
