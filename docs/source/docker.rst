Docker
======

The `Docker Hub image <https://hub.docker.com/r/yarroudh/optim3d>`_ requires
support for Linux AMD64 containers. Run the following commands in Bash or
Zsh from the directory containing your footprints and LiDAR files.

.. code-block:: bash

   docker pull --platform linux/amd64 yarroudh/optim3d:latest
   optim3d() {
     docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
       -v "$PWD:/data" yarroudh/optim3d:latest "$@"
   }
   optim3d doctor
   optim3d run --footprints buildings.gpkg --pointcloud lidar/ --workers 2
   optim3d validate --coverage

The shell shortcut works for the rest of the session. Use paths relative to
the mounted directory. All commands see the same inputs and output directory.
Facet runs by default. The optional GeoFlow engine also runs inside the
image without a Docker socket or nested containers.

To pull from GitHub Container Registry, use ``ghcr.io/yarroudh/optim3d:latest``
in place of ``yarroudh/optim3d:latest`` in both the pull command and the shortcut.

Local builds
------------

From the repository root, build and test the current checkout.

.. code-block:: bash

   docker build --platform linux/amd64 -t optim3d:local .
   bash tests/docker-smoke.sh optim3d:local

Use ``optim3d:local`` in the shortcut to run this build.
