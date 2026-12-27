"""The cells under the roads of an OpenStreetMap extract, without building a road graph.

A whole-state graph (network-build) does not fit in 32 GB for the large states, but cropping only needs the cells.
osmium (in the image) filters the extract and streams one road at a time, so memory stays small.

The roads are those of the cycling network the graph is built from (pyrosm's "cycling" filter), less parking aisles,
driveways and dirt tracks, which hold many cells that routes rarely need.
"""
import json
import os
import subprocess
import tempfile

# pyrosm's cycling filter: highway values it leaves out
EXCLUDED = {"abandoned", "construction", "no", "planned", "platform", "proposed", "raceway", "razed", "rest_area",
            "services", "bus_guideway", "corridor", "elevator", "escalator", "footway", "steps", "motor", "motorway",
            "motorway_link"}
# Also skipped when scoring ahead of time
SKIPPED_HIGHWAY = {"track"}
SKIPPED_SERVICE = {"parking_aisle", "driveway"}
CLOSED = {"no", "private"}


def keep(tags):
    """True when the road with these OSM tags gets scored."""
    highway = tags.get("highway")
    if not highway or highway in EXCLUDED or highway in SKIPPED_HIGHWAY or tags.get("area") == "yes":
        return False
    service = tags.get("service")
    if service == "private" or (highway == "service" and service in SKIPPED_SERVICE):
        return False
    # The most specific access tag a way carries decides whether it is closed to bicycles
    access = next((tags[k] for k in ("bicycle", "vehicle", "access") if k in tags), "")
    return not CLOSED.intersection(access.split(";"))


def cells_of_lines(lines, cells_along):
    """(roads kept, set of cells) from GeoJSON-sequence lines, as osmium export writes them."""
    cells, roads = set(), 0
    for line in lines:
        line = line.strip("\x1e \n")
        if not line:
            continue
        feature = json.loads(line)
        if keep(feature["properties"]):
            roads += 1
            cells.update(cells_along(feature["geometry"]["coordinates"]))
    return roads, cells


def road_cells(pbf, cells_along):
    """Sorted cells under the kept roads of a .osm.pbf file, and the number of roads."""
    with tempfile.TemporaryDirectory() as folder:
        highways = os.path.join(folder, "highways.osm.pbf")
        subprocess.run(["osmium", "tags-filter", pbf, "w/highway", "-o", highways], check=True)
        export = subprocess.Popen(["osmium", "export", highways, "--geometry-types=linestring", "-f", "geojsonseq", "-o", "-"],
                                  stdout=subprocess.PIPE, text=True)
        roads, cells = cells_of_lines(export.stdout, cells_along)
        if export.wait():
            raise RuntimeError(f"osmium export failed with code {export.returncode}")
    return sorted(cells), roads
