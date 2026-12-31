Installation
============

Docker is the recommended way to run Optim3D. The image includes Python,
Entwine, PDAL, OSMnx and GeoFlow. See :doc:`docker` for the setup and
an example that writes results back to the host.

Python and Conda
----------------

Use a Python installation for notebooks and development. From a checkout,
run these commands with Docker running.

.. code-block:: bash

   conda env create -f environment.yml
   conda activate optim3d
   python -m pip install -e ".[osm]"
   optim3d doctor

The default engine, ``geoflow-docker``, downloads and verifies the upstream
GeoFlow image on first use by doctor, run or reconstruct. The download is
about 104 MB. Pip installation and footprint processing can run without Docker.

For an existing native GeoFlow installation, use ``--engine geoflow``
on doctor, run and reconstruct. The ``geof`` executable and matching building
reconstruction plugins must be installed.
