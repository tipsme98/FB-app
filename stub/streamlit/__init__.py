"""Minimal Streamlit stub for offline analysis of FB-app.py."""
import types
import contextlib


class _Secrets(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)


class _SS(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            return None

    def __setattr__(self, k, v):
        self[k] = v


session_state = _SS()
secrets = _Secrets()
query_params = {}


def cache_data(*a, **k):
    def deco(fn):
        return fn
    if a and callable(a[0]) and not k:
        return a[0]
    return deco


def cache_resource(*a, **k):
    return cache_data(*a, **k)


def _noop(*a, **k):
    return None


def _ctx(*a, **k):
    return contextlib.nullcontext()


def _columns(spec, *a, **k):
    n = spec if isinstance(spec, int) else len(spec)
    return [_noop] * n


class _Any:
    def __getattr__(self, k):
        return _noop

    def __call__(self, *a, **k):
        return _Any()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter([])

    def __getitem__(self, k):
        return _Any()


for _name in ('sidebar', 'container', 'expander', 'form', 'tabs', 'spinner', 'empty'):
    globals()[_name] = _Any()


def _tabs(*a, **k):
    return [_Any() for _ in range(len(a) if a and isinstance(a[0], (list, tuple)) else (a[0] if a and isinstance(a[0], int) else 1))]


def fragment(*a, **k):
    def deco(fn):
        return fn
    if a and callable(a[0]):
        return a[0]
    return deco


def experimental_rerun(*a, **k):
    raise RuntimeError('rerun')


def dialog(*a, **k):
    def deco(fn):
        return fn
    return deco


def _fallback(name):
    g = globals()
    if name not in g:
        g[name] = _noop
    return g[name]


def __getattr__(name):
    return _fallback(name)
