"""Compatibility import for the shared real-data analysis desktop page."""
from src.qt.analysis_widget import AnalysisWidget


class ResearchWidget(AnalysisWidget):
    """Keep the previous import path without a separate process or mock UI."""

    def __init__(self, output_dir=None, symbols="", data_identity="real", backend="dsh", parent=None):
        super().__init__(output_dir=output_dir, symbols=symbols, data_identity=data_identity,
                         settings_provider=lambda: {"default_backend": backend, "role_backends": {}},
                         parent=parent)
