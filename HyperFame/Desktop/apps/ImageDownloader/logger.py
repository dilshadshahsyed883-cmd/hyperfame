"""Console-to-GUI logging bridge that never discards diagnostics."""
import sys
import traceback


class _StreamProxy:
    def __init__(self, owner, fallback, mirror=False):
        self.owner = owner
        self.fallback = fallback
        self.mirror = mirror

    def write(self, text):
        if not isinstance(text, str):
            text = str(text)
        if not text:
            return 0

        hooks = tuple(self.owner.log_hooks)
        if hooks:
            self.owner.log(text)
            # Always mirror stderr so startup exceptions remain visible in CMD.
            if self.mirror:
                self.fallback.write(text)
        else:
            self.fallback.write(text)
        return len(text)

    def flush(self):
        try:
            self.fallback.flush()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self.fallback, name)


class Logger:
    def __init__(self):
        self.log_hooks = []
        self.saved_stdout = sys.stdout
        self.saved_stderr = sys.stderr
        self.stdout_proxy = _StreamProxy(self, self.saved_stdout)
        self.stderr_proxy = _StreamProxy(self, self.saved_stderr, mirror=True)
        sys.stdout = self.stdout_proxy
        sys.stderr = self.stderr_proxy

    def log(self, text):
        lines = text.splitlines()
        if not lines and text:
            lines = [text]
        for line in lines:
            for hook in tuple(self.log_hooks):
                try:
                    hook(line)
                except Exception:
                    self.saved_stderr.write(traceback.format_exc())
                    self.saved_stderr.flush()

    def write(self, text):
        return self.stdout_proxy.write(text)

    def flush(self):
        self.stdout_proxy.flush()
        self.stderr_proxy.flush()


logger = Logger()
