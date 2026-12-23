"""NOAA GFS 0.25° short forecast. Select GRIB messages by byte range."""
import base64
import concurrent.futures
import datetime as dt
import io
import json
import sys
import urllib.request
from pathlib import Path

import geonamescache
import eccodes as ec
import numpy as np
from PIL import Image

FIELDS = ['TCDC:entire atmosphere', 'HCDC:high cloud layer', 'PRATE:surface',
          'GUST:surface', 'TMP:2 m above ground', 'CSNOW:surface', 'LAND:surface',
          'UGRD:10 m above ground', 'VGRD:10 m above ground']


def request(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=30) as response:
        if headers and response.status != 206:
            raise ValueError('expected partial GFS response')
        return response.read()


def forecast(valid, cycle):
    hour = int((valid-cycle).total_seconds() / 3600)
    url = (f'https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{cycle:%Y%m%d/%H}/atmos/'
           f'gfs.t{cycle:%H}z.pgrb2.0p25.f{hour:03}')
    index = request(url+'.idx').decode().splitlines()

    def load(field):
        i = next(i for i, s in enumerate(index) if f':{field}:{hour} hour fcst:' in s)
        start, end = [int(line.split(':')[1]) for line in index[i:i+2]]
        if not 0 < end-start < 8000000:
            raise ValueError(field)
        data = request(url, {'Range': f'bytes={start}-{end-1}'})
        if len(data) != end-start or not data.startswith(b'GRIB'):
            raise ValueError('Incomplete '+field)
        return data

    def decode(data):
        handle = ec.codes_new_from_message(data)
        try:
            if [ec.codes_get(handle,k) for k in ('Ni','Nj','latitudeOfFirstGridPointInDegrees',
                    'longitudeOfFirstGridPointInDegrees','validityDate','validityTime')] != [
                    1440,721,90,0,int(valid.strftime('%Y%m%d')),valid.hour*100]:
                raise ValueError('Unexpected GFS grid/time')
            return ec.codes_get_values(handle).reshape(721,1440).astype('float32')
        finally:
            ec.codes_release(handle)
    with concurrent.futures.ThreadPoolExecutor(4) as workers:
        return [decode(data) for data in workers.map(load,FIELDS)]


def extremes(temp, rain, gust, snow, land):
    # Separate peaks on a sphere, including the longitude wrap and polar convergence.
    lat, lon = np.mgrid[90:-90.25:-.25,0:360:.25]
    phi, lam = np.radians(lat), np.radians(lon)
    events = []
    for kind, values, mask in [
            ('rain', rain, (rain>=20)&(snow<.5)),
            ('gust', gust, gust>=32),
            ('snow', rain, (rain>=2)&(snow>=.5)),
            ('hot', temp, (temp>=40)&(land>.5)),
            ('cold', -temp, (temp<=-40)&(land>.5)&(lat>-66))]:
        mask &= np.abs(lat)<66.5
        for _ in range(4):
            if not mask.any():
                break
            y,x = np.unravel_index(np.argmax(np.where(mask,values,-np.inf)),mask.shape)
            events.append(dict(kind=kind, lat=float(lat[y,x]),lon=float((lon[y,x]+180)%360-180),
                               temp=round(float(temp[y,x]),1),rain=round(float(rain[y,x]),1),
                               gust=round(float(gust[y,x]),1),snow=bool(snow[y,x]>=.5),land=bool(land[y,x]>.5)))
            cosine = np.sin(phi)*np.sin(phi[y,x])+np.cos(phi)*np.cos(phi[y,x])*np.cos(lam-lam[y,x])
            mask &= cosine<np.cos(np.radians(12))
    # GeoNames nearest city provides a reference point, not a claim about the city itself.
    cities=list(geonamescache.GeonamesCache(min_city_population=500).get_cities().values())
    cy,cx=np.radians([(c['latitude'],c['longitude']) for c in cities]).T
    for event in events:
        y,x=np.radians([event['lat'],event['lon']])
        dot=np.sin(y)*np.sin(cy)+np.cos(y)*np.cos(cy)*np.cos(cx-x)
        i=int(dot.argmax())
        km=round(6371*np.arccos(np.clip(dot[i],-1,1)))
        if event['land'] or km<=80:
            event.update(city=cities[i]['name'],country=cities[i]['countrycode'],km=km)
    return events


GDACS='https://www.gdacs.org/gdacsapi/api/'


def storm_track(features,valid):
    # GDACS 分段按强度分组而非按时间排序，沿观测与预测的交点找到最新中心。
    lines=[f for f in features if f['geometry']['type']=='LineString' and
           isinstance(f['properties'].get('forecast'),bool)]
    if not lines:
        return None
    meta=lines[0]['properties']
    issued=dt.datetime.fromisoformat(meta['polygondate'].rstrip('Z')).replace(tzinfo=dt.timezone.utc)
    if not dt.timedelta(0)<=valid-issued<=dt.timedelta(hours=18):
        return None
    segments=[]
    for f in lines:
        coords=f['geometry']['coordinates']
        if len(coords)<2 or not all(-180<=x<=180 and abs(y)<66.5 for x,y in coords):
            continue
        segments.append(dict(path=coords,forecast=f['properties']['forecast']))
    ahead=[s['path'] for s in segments if s['forecast']]
    ends=[s['path'][-1] for s in segments if not s['forecast']]
    if not ahead:
        return None
    center=next((s[0] for s in ahead if s[0] in ends),None)
    if not center:
        center=next((s[0] for s in ahead if s[0] not in [a[-1] for a in ahead]),None)
    if not center:
        return None
    return dict(kind='cyclone',name=meta['eventname'],lon=center[0],lat=center[1],issued=issued.isoformat(),
                source=meta.get('source') or 'GDACS',segments=segments)


def gdacs(path):
    for host in (GDACS, GDACS.replace('www.', ''), GDACS):
        try:
            body=request(host+path)
            return json.loads(body)['features'] if body else []
        except Exception as exc:
            error=exc
    raise error


def cyclones(valid):
    since=(valid-dt.timedelta(days=4)).date()
    features=gdacs(f'events/geteventlist/SEARCH?eventlist=TC&fromdate={since}&todate={valid.date()}&alertlevel=Green,Orange,Red')
    storms=[]
    for item in features:
        p=item['properties']
        if p['eventtype']!='TC' or str(p['iscurrent']).lower()!='true':
            continue
        endpoint='polygons/getgeometry?eventtype=TC&eventid=%d&episodeid=%d'%(int(p['eventid']),int(p['episodeid']))
        track=storm_track(gdacs(endpoint),valid)
        if track:
            storms.append(track)
    return storms


def build(valid,cycle,fields):
    cloud, high, precipitation, gust, kelvin, snow, land, u, v = fields
    temp, rain = kelvin-273.15, precipitation*3600
    if not (np.all(np.isfinite(fields)) and temp.min()>-120 and temp.max()<80 and
            cloud.max()<=101 and rain.max()<1000 and gust.max()<200):
        raise ValueError('Invalid weather field')
    # RGB stores cloud depth, high cloud and instantaneous precipitation rate.
    rgb=np.stack((cloud*2.55,high*2.55,np.sqrt(np.clip(rain,0,36))*42.5),axis=-1)
    buf=io.BytesIO()
    Image.fromarray(np.clip(rgb,0,255).astype('uint8')).save(buf,format='PNG',optimize=True)
    wind=np.stack((u[::8,::8],v[::8,::8]),axis=-1)
    return dict(valid=valid.isoformat(),cycle=cycle.isoformat(),events=extremes(temp,rain,gust,snow,land),
                texture=base64.b64encode(buf.getvalue()).decode(),
                wind=base64.b64encode(np.clip(np.rint(wind*2),-127,127).astype('int8').tobytes()).decode())


if __name__=='__main__':
    valid=dt.datetime.now(dt.timezone.utc).replace(minute=0,second=0,microsecond=0)
    for lag in (4,10,16):
        cycle=valid-dt.timedelta(hours=lag)
        cycle=cycle.replace(hour=cycle.hour//6*6)
        try:
            result=build(valid,cycle,forecast(valid,cycle))
            break
        except Exception as e:
            print(cycle,e,flush=True)
    else:
        raise RuntimeError('No complete GFS run')
    try:
        result['storms']=cyclones(valid)
    except Exception as e:
        print('GDACS unavailable',e)
        result['storms']=None
    Path(sys.argv[1]).write_text(json.dumps(result,separators=(',',':'),allow_nan=False))
    print(valid,cycle,len(result['events']),'events')
