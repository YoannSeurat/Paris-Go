import json
import pickle
import sys

def check():
    with open('../data/metro_graph.pkl', 'rb') as f:
        g = pickle.load(f)
    
    routes = set()
    stops = set()
    for _, d in g.nodes(data=True):
        if d.get('route_id'): routes.add(d['route_id'])
        if d.get('stop_id'): stops.add(d['stop_id'])
        if d.get('physical_station'): stops.add(d['physical_station'])
        
    print(f"Loaded {len(routes)} routes and {len(stops)} stops from graph")
    
    import requests
    from config import API_KEY
    res = requests.get('https://prim.iledefrance-mobilites.fr/marketplace/v2/navitia/commercial_modes/commercial_mode:Metro/line_reports', headers={'apikey': API_KEY}).json()
    disruptions = res.get('disruptions', [])
    print(f"Loaded {len(disruptions)} disruptions from API")
    
    count_routes = 0
    count_stops = 0
    
    for d in disruptions:
        matched = False
        objs = d.get('impacted_objects', [])
        for o in objs:
            pt = o.get('pt_object', {})
            obj_type = pt.get('embedded_type', '')
            raw_id = pt.get('id', '')
            
            stripped = raw_id
            if obj_type == 'line' and raw_id.startswith('line:'):
                stripped = raw_id[5:]
                if stripped in routes:
                    count_routes += 1
                    matched = True
                    break
            elif obj_type == 'stop_area' and raw_id.startswith('stop_area:'):
                stripped = raw_id[10:]
                if stripped in stops:
                    count_stops += 1
                    matched = True
                    break
            elif obj_type == 'stop_point' and raw_id.startswith('stop_point:'):
                stripped = raw_id[11:]
                if stripped in stops:
                    count_stops += 1
                    matched = True
                    break
        if matched:
            pass


    print(f"Matches routes: {count_routes}, matches stops: {count_stops}")

if __name__ == '__main__':
    check()
