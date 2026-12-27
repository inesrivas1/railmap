import { Point, Rectangle, QuadTree } from './quadtree.js'
import { stationsWithin } from './route.js'

// turn coordinates to km
function toKm(coordinates) {
    return [coordinates[0] * 67, coordinates[1] * 111];
}

export function buildTree(stations) {
    const boundary = new Rectangle(0, 6000, 1000, 1000);

    // initialise quad tree and add every station
    const tree = new QuadTree(boundary, 4);
    for (const station of stations.features) {
        const [x, y] = toKm(station.geometry.coordinates);
        tree.insert(new Point(x, y, station));
    }

    return tree;
}


// how many km along the track count as close for each zoom level
const CLOSE = { 4: 40, 5: 20, 6: 10, 7: 5, 8: 2.5, 9: 1.2, 10: 0.6, 11: 0.3 };

export function trackClusters(stations, distances, tree, zoom) {
    const radius = CLOSE[zoom];
    const alreadyClustered = {};
    const clusters = [];

    for (const station of stations.features) {
        const id = String(station.properties.StationId);
        if (alreadyClustered[id]) continue;

        // get close stations in the quad tree
        const [x, y] = toKm(station.geometry.coordinates);
        const square = new Rectangle(x, y, radius * 1.2, radius * 1.2);
        const inSquare = tree.query(square);

        // get all stations close by track to the station
        const distanceByTrack = stationsWithin(distances, id, radius * 1000);

        // add stations from the square to the cluster if they're in distanceByTrack and not in a cluster yet
        const cluster = [];
        for (const point of inSquare) {
            const otherId = String(point.userData.properties.StationId);
            if (distanceByTrack[otherId] !== undefined && !alreadyClustered[otherId]) {
                cluster.push(point.userData);
                alreadyClustered[otherId] = true;
            }
        }
        clusters.push(cluster);
    }
    return clusters;
}

// place a cluster in the average position of all clustered stations
export function clusterFeature(members) {
    let longSum = 0;
    let latSum = 0;
    for (const station of members) {
        longSum += station.geometry.coordinates[0];
        latSum += station.geometry.coordinates[1];
    }
    return {
        type: 'Feature',
        properties: {
            point_count: members.length,
            point_count_abbreviated: String(members.length)
        },
        geometry: {
            type: 'Point',
            coordinates: [longSum / members.length, latSum / members.length]
        }
    };
}