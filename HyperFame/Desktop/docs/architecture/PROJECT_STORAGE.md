# HyperFame Project and Output Storage

HyperFame uses one permanent shared storage directory on the Windows Desktop:

`Desktop/HyperFame/Zip and Project Folder/`

All new native project folders are created directly inside this directory. Final FFmpeg and HyperFrames renders, original-format GPU Worker ZIP packages, and separately exported timeline, Concat and caption files are also saved directly into this same directory.

There are no separate `Projects`, `ZIP`, or `Output` subdirectories. Project-internal working folders (media, audio, temporary render work and engine workspaces) remain inside each project folder where existing engines require them.

The application creates the shared directory automatically when it starts or when a storage operation runs. Existing projects opened from another location remain usable; new projects and exported deliverables use the shared directory. Existing files are never overwritten: repeated output names receive a numbered suffix.
