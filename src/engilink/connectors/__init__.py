from .autocad import AutoCADConnector


def all_connectors():
    """Tambahkan konektor baru (BricsCAD, Revit, ...) di daftar ini."""
    return [AutoCADConnector()]
