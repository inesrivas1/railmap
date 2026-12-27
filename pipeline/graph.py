import json
import math

import geopandas
import networkx as nx
import pandas
from shapely.geometry import LineString, Point
from shapely.ops import substring

path = "../public/data/"

# Load railways and split them at the junctions
def load_railways():
    railways = geopandas.read_file("railways-osm.geojson")
    railways = railways.explode(index_parts=False)
    railways = railways.rename(columns={"@id": "osm_id"})
    railways = railways[["osm_id", "name", "maxspeed", "electrified", "voltage", "usage", "service", "gauge", "operator", "ref", "geometry"]]

    count = {}
    for line in railways.geometry:
        for point in set(line.coords):
            count[point] = count.get(point, 0) + 1

    parts = []
    for _, track in railways.iterrows():
        points = list(track.geometry.coords)
        part = [points[0]]
        for point in points[1:]:
            part.append(point)
            if count[point] >= 2:
                info = track.to_dict()
                info["geometry"] = LineString(part)
                parts.append(info)
                part = [point]
        if len(part) >= 2:
            info = track.to_dict()
            info["geometry"] = LineString(part)
            parts.append(info)

    railways = geopandas.GeoDataFrame(parts, crs=railways.crs)
    railways = railways.to_crs(27700)
    return railways


# Load stations
def load_stations():
    stations = geopandas.read_file(path + "StopsGB.geojson")
    is_open = stations.Closing.isin(["still open"])
    is_real = stations.ghost_entry == "False"
    stations = stations[is_open & is_real]
    stations = stations.to_crs(27700)
    return stations


# snap stations onto the railways
def snap_stations(stations, railways):
    nearest = geopandas.sjoin_nearest(stations, railways[["geometry"]], max_distance=500)
    close = geopandas.sjoin(stations, railways[["geometry"]], predicate="dwithin", distance=50)
    matches = pandas.concat([nearest, close])
    matches = matches.reset_index()
    matches = matches.drop_duplicates(["index", "index_right"])

    station_points = {}
    snap_info = {}
    new_parts = []
    for track_id, stations_on_track in matches.groupby("index_right"):
        track = railways.loc[track_id]
        line = track.geometry
        cuts = [0, line.length]

        for _, station in stations_on_track.iterrows():
            along = line.project(station.geometry)
            point = line.interpolate(along)
            station_id = int(station.StationId)
            if station_id not in station_points:
                station_points[station_id] = []
            station_points[station_id].append((point.x, point.y))
            cuts.append(along)

            moved = station.geometry.distance(point)
            if station_id not in snap_info or moved < snap_info[station_id]["snap_distance_m"]:
                snap_info[station_id] = {
                    "osm_id": track["osm_id"],
                    "track_name": track["name"],
                    "snap_distance_m": round(moved, 1),
                }

        cuts = sorted(set(cuts))
        for i in range(len(cuts) - 1):
            info = track.to_dict()
            info["geometry"] = substring(line, cuts[i], cuts[i + 1])
            new_parts.append(info)

    for station_id, points in station_points.items():
        for other_point in points[1:]:
            if other_point != points[0]:
                link = LineString([points[0], other_point])
                new_parts.append({"osm_id": None, "name": "station link", "geometry": link})

    railways = railways.drop(matches["index_right"].unique())
    new_parts = geopandas.GeoDataFrame(new_parts, crs=railways.crs)
    railways = pandas.concat([railways, new_parts], ignore_index=True)
    return railways, station_points, snap_info


# build graph
def build_graph(railways):
    graph = nx.Graph()
    for line in railways.geometry:
        start = line.coords[0]
        end = line.coords[-1]
        length = line.length
        if graph.has_edge(start, end) and graph[start][end]["length"] <= length:
            continue
        graph.add_edge(start, end, length=length)
    return graph


# choose the unvisited point with the smallest distance so far
def closest_unvisited(best, visited):
    closest = None
    for point in best:
        if point in visited:
            continue
        if closest is None or best[point] < best[closest]:
            closest = point
    return closest


# find the neighbours of the start stations
def find_neighbours(graph, owner, station_id, points):

    # dictionary of { (x, y) : distance so far }
    best = {}
    for point in points:
        best[point] = 0
    visited = {}

    # dictionary of { station_id : distance }
    found = {}

    while True:
        current = closest_unvisited(best, visited)
        if current is None:
            return found
        visited[current] = True

        other = owner.get(current)
        if other is not None and other != station_id and other not in found:
            found[other] = best[current]
        if other is not None and current not in points:
            continue

        for next_point in graph.neighbors(current):
            via_current = best[current] + graph[current][next_point]["length"]
            if next_point not in best or via_current < best[next_point]:
                best[next_point] = via_current


# build distance matrix: track distance from every station to its neighbouring stations
def build_distance_matrix(graph, station_points):

    # dictionary of { (x, y) : station_id }
    owner = {}
    for station_id, points in station_points.items():
        for point in points:
            owner[point] = station_id

    # dictionary of { start : { end : distance } }
    distances = {}
    for station_id in station_points:
        distances[station_id] = {}

    for station_id, points in station_points.items():
        found = find_neighbours(graph, owner, station_id, points)
        for other, distance in found.items():
            distance = round(max(distance, 0.1), 1)
            if other not in distances[station_id] or distance < distances[station_id][other]:
                distances[station_id][other] = distance
                distances[other][station_id] = distance

    return distances

# save data to GeoJSON files
def save_to_geojson(railways, stations, station_points, snap_info):
    railways["length_m"] = railways.geometry.length.round(1)
    edges = railways.to_crs(4326)
    edges.to_file(path + "graph-edges.geojson", driver="GeoJSON", COORDINATE_PRECISION=6)

    stations = stations[stations.StationId.isin(list(station_points.keys()))]
    original = stations.to_crs(4326)

    rows = []
    for index, station in stations.iterrows():
        station_id = int(station.StationId)
        info = snap_info[station_id]
        rows.append({
            "StationId": station_id,
            "Station": station.Station,
            "Opening": station.Opening,
            "Closing": station.Closing,
            "Company": station.Company,
            "selected_entity": station.selected_entity,
            "original_lon": round(original.loc[index].geometry.x, 6),
            "original_lat": round(original.loc[index].geometry.y, 6),
            "osm_id": info["osm_id"],
            "track_name": info["track_name"],
            "snap_distance_m": info["snap_distance_m"],
            "tracks_at_station": len(station_points[station_id]),
            "geometry": Point(station_points[station_id][0]),
        })

    stations = geopandas.GeoDataFrame(rows, crs=27700)
    stations = stations.to_crs(4326)
    stations.to_file(path + "graph-stations.geojson", driver="GeoJSON", COORDINATE_PRECISION=6)


if __name__ == "__main__":
    railways = load_railways()
    print("Railways loaded and split at the junctions.")
    
    stations = load_stations()
    print("Stations loaded.")
    
    railways, station_points, snap_info = snap_stations(stations, railways)
    print("Station snapped into railway tracks.")
    
    graph = build_graph(railways)
    print("Graph of railways was created")
    
    distances = build_distance_matrix(graph, station_points)
    print("Distance matrix was creared")

    with open(path + "track-distances.json", "w") as file:
        json.dump(distances, file, indent=2)
    save_to_geojson(railways, stations, station_points, snap_info)
    print("Data was saved to GeoJSON files.")

