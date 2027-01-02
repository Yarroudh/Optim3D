Tutorial
========

Start in a directory containing a building footprint file named
``buildings.gpkg`` and a folder named ``lidar`` with classified LAS or LAZ
files. For Docker, use the shell shortcut from :doc:`docker`.

.. code-block:: bash

   optim3d doctor
   optim3d index2d buildings.gpkg
   optim3d index3d lidar/
   optim3d tile3d
   optim3d status

Each occupied tile has a set of footprints and a matching LAS file.
Reconstruct the buildings with Facet and check the outputs.

.. code-block:: bash

   optim3d reconstruct
   optim3d validate --coverage

Open the CityJSON tiles in ``output/model/cityjson/``. Choose LoD 2.2 to
inspect roof shapes. To repeat the entire workflow and skip completed
stages with unchanged inputs, run the following command.

.. code-block:: bash

   optim3d run --footprints buildings.gpkg --pointcloud lidar/ --resume

Command reference
-----------------

.. click:: optim3d.cli:cli
   :prog: optim3d
   :nested: full
