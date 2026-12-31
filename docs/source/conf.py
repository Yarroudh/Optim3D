from importlib.metadata import version as package_version

project = "Optim3D"
author = "Anass Yarroudh"
copyright = "University of Liège"
version = release = package_version("optim3d")
extensions = ["sphinx_click"]
html_theme = "sphinx_rtd_theme"
exclude_patterns = ["_build"]
