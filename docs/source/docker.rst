Docker
======

From the directory with your footprints and LiDAR, run the following in
Bash or Zsh. The `Docker Hub image <https://hub.docker.com/r/yarroudh/optim3d>`_
uses Linux amd64. On Apple Silicon, enable amd64 emulation.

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
GeoFlow runs inside the image without a Docker socket or nested containers.

Local builds
------------

From the repository root, build and test the current checkout.

.. code-block:: bash

   docker build --platform linux/amd64 -t optim3d:local .
   bash tests/docker-smoke.sh optim3d:local

Use ``optim3d:local`` in the shortcut to run this build. This also works if
Docker Hub still serves the legacy image without the doctor command.
