"""PyInstaller runtime hook: PySide6(shiboken) x pynput(six) crash fix.

Frozen builds import PySide6 first (PyInstaller's own runtime hook), which
installs shibokensupport's import listener. That listener calls
inspect.getsource() on every subsequently imported module; six's
_SixMetaPathImporter lacks the `_path` attribute importlib's module-repr
path expects, raising AttributeError during `import pynput`.

Importing six here (before PySide6 exists) and giving its importer a `_path`
makes it inspectable. Harmless when six is absent.
"""
try:
    import six

    if not hasattr(six._importer, "_path"):
        six._importer._path = None
    if not hasattr(type(six._importer), "_path"):
        type(six._importer)._path = None
except Exception:
    pass
