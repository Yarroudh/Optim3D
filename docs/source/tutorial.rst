Tutorial
========

From a source checkout, use the session shortcut from :doc:`docker`.
Generate two footprints and a classified point cloud with the same image.

.. code-block:: bash

   docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
     -v "$PWD:/data" --entrypoint python yarroudh/optim3d:latest examples/sample.py
   optim3d index2d "sample-data/two buildings.gpkg" --max 1
   optim3d index3d "sample-data/input scan.las"
   optim3d tile3d
   optim3d status

The lower-left and upper-right quadrants contain buildings. Their tile IDs
are 0 and 3. Empty quadrants appear only in the quadtree layer. The footprint
tiles, buffered processing areas and LAS tiles share these IDs.

Run the remaining stages with the default GeoFlow engine.

.. code-block:: bash

   optim3d reconstruct
   optim3d validate

To process everything in one command, run the following. Keep the same input paths
and partitioning options when resuming an interrupted job.

.. code-block:: bash

   optim3d run --footprints "sample-data/two buildings.gpkg" --pointcloud "sample-data/input scan.las" --max 1 --resume

Command reference
-----------------

.. click:: optim3d.cli:cli
   :prog: optim3d
   :nested: full
