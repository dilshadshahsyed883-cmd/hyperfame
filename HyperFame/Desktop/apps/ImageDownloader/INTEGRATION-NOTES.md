# Image Downloader source bundle for HyperFame

This is the supplied Image Downloader application source, cleaned of backups and bytecode caches.

## Important compatibility note
The supplied application is PyQt5 (`mainwindow.py`, `tools_ui.py`, generated UI modules). HyperFame Desktop is PySide6. Do not import these PyQt5 modules into the HyperFame PySide6 process: mixing the two Qt bindings in one process is unsupported.

This bundle is source staging only. It is not yet an embedded PySide6 port. To complete true in-tab integration, port the widgets/signals/UI classes to PySide6 and reconcile settings/output paths with HyperFame. Keep PyQt5 dependencies isolated; do not add PyQt5 to HyperFame's main desktop requirements.

Runtime dependencies for the original standalone source are listed in `requirements.txt`.
