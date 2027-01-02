Installation
============

Docker is the recommended way to run Optim3D. The image includes Facet,
GeoFlow, Entwine, PDAL and OSMnx. See :doc:`docker` for setup instructions.

Python and Conda
----------------

For local development, install Conda and Rust 1.89 or newer. From a checkout,
install the Python package and the Facet executable.

.. code-block:: bash

   conda env create -f environment.yml
   conda activate optim3d
   python -m pip install -e ".[osm]"
   cargo install --locked --path engine
   optim3d doctor

Ensure Cargo's binary directory is on PATH so Optim3D can find
``optim3d-facet``.

Reconstruction engines
----------------------

Facet is the default for ``run``, ``reconstruct`` and ``doctor``. It produces
LoD 0 footprints and LoD 1.2, 1.3 and 2.2 solids. Select one level at a
time in the viewer. Inspect ``facet_issues`` on Buildings for omitted
parts and ``fallback`` on BuildingParts for simplified roofs.

Facet processes buildings in parallel within each tile. Set ``--workers``
on the command line or ``max_workers`` in Python to share a worker budget
across tiles. Set it to one for sequential processing.

Select ``--engine geoflow-docker`` for the bundled GeoFlow release. Outside
the Optim3D image, this option requires Docker and downloads the verified
GeoFlow image on first use. Select ``--engine geoflow`` for an installation
with ``geof`` and the building reconstruction plugins already on PATH.
