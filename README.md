# Prism Pipeline

This is the official repository of the Prism Pipeline.

Prism automates and simplifies the workflow of animation and VFX projects.

You can find more information on the website:

https://prism-pipeline.com/

This repository contains the Prism core application and the officially available open source plugins.
Additional features and plugins are available on the Prism website.


## Getting Started

On the [website](https://prism-pipeline.com/downloads/) you can find the latest official installer.

For a getting started guide about how to use Prism see the [Documentation](https://prism-pipeline.com/docs/latest/).


## Installing

Download the installer from the [website](https://prism-pipeline.com/downloads/)
(This version allows you to automatically update Prism and install new plugins)

or to install Prism manually with the development environment script (no dependency download or batch files needed):
* Download or clone this repository.

* Open a PowerShell window in the "Prism" folder of this repository and run:

  ```powershell
  powershell -ExecutionPolicy Bypass -File .\Install-DevEnvironment.ps1
  ```

  The script installs [uv](https://docs.astral.sh/uv/) if it is missing, then uses it to set up
  Python 3.11 in "Prism\Python311" and the required libraries in "Prism\PythonLibs".
  It also downloads FFmpeg to "Prism\Tools\FFmpeg".
  Use `-Force` to rebuild an existing environment, `-SkipFFmpeg` to skip the FFmpeg download
  and `-IncludeOIIO` to additionally install OpenImageIO.

* Now the "Prism" folder should contain the folders like:
"Plugins", "Python311", "PythonLibs", "Scripts", "Tools", ...

* Launch Prism by running `Prism\Python311\Prism.exe Prism\Scripts\PrismCore.py`
(or pass `-Launch` to the install script to start Prism right after the installation).

## License

This project is licensed under the GNU LGPL-3.0-or-later License - see the [license-LGPL.txt](license-LGPL.txt) file for details.