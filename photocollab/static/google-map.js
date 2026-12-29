// Google Maps in a page of its own, so that only this page may run Google's scripts. app.js shows it in a frame and calls
// openMap, which gives the few things it needs of a map.
window.openMap = ({ key, lat, lon, zoom, kinds = true, moved, failed, walked = () => {} }) => new Promise((ready) => {
  window.gm_authFailure = () => failed('Google did not accept the key of this app for this address. The owner can check the key in the Google Cloud console.');
  window.mapsLoaded = () => {
    const map = new google.maps.Map(document.getElementById('map'), { center: { lat, lng: lon }, zoom, mapTypeControl: kinds, streetViewControl: false, fullscreenControl: false, clickableIcons: false, gestureHandling: 'greedy' });
    let marker = null;
    const put = (at) => {
      if (marker) marker.setPosition(at);
      else {
        marker = new google.maps.Marker({ position: at, map, draggable: true, title: 'The pin', zIndex: 2 });
        marker.addListener('dragend', moved);
      }
      moved();
    };
    const plain = (at) => ({ lat: at.lat(), lon: at.lng() });
    map.addListener('click', (event) => put(event.latLng));
    const street = streetBeside(map, plain, walked);
    ready({
      show: (place, near) => { map.setCenter({ lat: place.lat, lng: place.lon }); map.setZoom(near); },
      put: (place) => put({ lat: place.lat, lng: place.lon }),
      middle: () => plain(map.getCenter()),
      pin: () => marker && plain(marker.getPosition()),
      close: () => {},
      kind: (satellite) => map.setMapTypeId(satellite ? 'hybrid' : 'roadmap'),
      street,
    });
  };
  const script = document.createElement('script');
  script.src = 'https://maps.googleapis.com/maps/api/js?' + new URLSearchParams({ key, loading: 'async', callback: 'mapsLoaded', auth_referrer_policy: 'origin' });
  script.onerror = () => failed('Google Maps could not be loaded. Check the internet connection.');
  document.head.append(script);
});

// Street View beside the map, with an arrow on the map for where it is and which way it looks. Walking in one moves the
// other. Google charges each time that Street View is made, but not for moving in it, so it is made once, and only when
// it is first shown. `walked` is called with where it is now, or null if there is none where somebody wanted to go.
function streetBeside(map, plain, walked) {
  const view = document.getElementById('street'), point = (at) => ({ lat: at.lat, lng: at.lon });
  let panorama = null, arrow = null, turn = 0;
  const shown = () => document.body.classList.contains('split');
  const split = (on) => { document.body.classList.toggle('split', on); arrow?.setMap(on ? map : null); };
  const icon = (heading) => ({ path: 'M0 0L-11-30Q0-37 11-30ZM-6 0A6 6 0 1 0 6 0A6 6 0 1 0-6 0Z', fillColor: '#ffd12e', fillOpacity: .85, strokeColor: '#222', strokeWeight: 1.5, rotation: heading });
  // The closest Street View to a spot, or null if there is none within a kilometre. Asking for this is free.
  const closest = async (at) => {
    const { StreetViewService } = await google.maps.importLibrary('streetView');
    const [data, status] = await new Promise((done) => {
      new StreetViewService().getPanorama({ location: point(at), radius: 1000, preference: 'nearest', sources: ['outdoor'] }, (...found) => done(found))
        ?.catch(() => {}); // the same news again
    });
    if (status === 'ZERO_RESULTS') return null;
    if (status !== 'OK') throw new Error('Google could not say whether there is Street View here.');
    return { pano: data.location.pano, ...plain(data.location.latLng) };
  };
  const inside = (at) => map.getBounds()?.contains(point(at)) ?? true;
  const here = () => panorama?.getPosition() && plain(panorama.getPosition());
  const arrived = () => {
    const at = here();
    if (!at || !shown()) return;
    arrow.setPosition(point(at));
    if (!inside(at)) map.panTo(point(at));
    walked(at);
  };
  // Goes to the Street View closest to where somebody put the arrow or moved the map, still looking the same way.
  const jump = async (at) => {
    const mine = ++turn, found = await closest(at).catch(() => null);
    if (mine !== turn || !shown()) return;
    if (found) panorama.setPano(found.pano); else { arrow.setPosition(point(here())); walked(null); }
  };
  const make = (found, look) => {
    panorama = new google.maps.StreetViewPanorama(view, { pano: found.pano, pov: { heading: look.heading, pitch: look.pitch }, zoom: look.zoom, fullscreenControl: false, enableCloseButton: false, motionTracking: false, motionTrackingControl: false, imageDateControl: true });
    arrow = new google.maps.Marker({ position: point(found), map, draggable: true, zIndex: 1, title: 'Where Street View is', icon: icon(look.heading) });
    panorama.addListener('position_changed', arrived);
    panorama.addListener('pov_changed', () => arrow.setIcon(icon(panorama.getPov().heading)));
    arrow.addListener('dragend', () => jump(plain(arrow.getPosition())));
    map.addListener('dragend', () => { if (shown() && here() && !inside(here())) jump(plain(map.getCenter())); });
  };
  // Shows both the arrow and the pin, as close as that allows.
  const fit = (one, two) => {
    const slant = Math.cos(one.lat * Math.PI / 180), metres = 111200 * Math.hypot(one.lat - two.lat, (one.lon - two.lon) * slant), room = Math.min(map.getDiv().clientWidth, map.getDiv().clientHeight) || 400;
    map.setCenter({ lat: (one.lat + two.lat) / 2, lng: (one.lon + two.lon) / 2 });
    map.setZoom(Math.max(9, Math.min(18, Math.floor(Math.log2(156543 * slant * room * .6 / Math.max(metres, 1))))));
  };
  return {
    // Opens Street View close to a spot. `aim` gets where that is and how wide the view is, and says how to look. With
    // `pin`, the map moves so that both can be seen. Gives where it is, null if there is none, or undefined if something
    // else was asked meanwhile.
    look: async (at, aim, pin) => {
      const mine = ++turn, found = await closest(at);
      if (mine !== turn) return undefined;
      split(Boolean(found));
      if (!found) return null;
      const { fov, ...look } = aim(found, view.clientWidth);
      look.zoom = Math.log2(180 / fov);
      if (!panorama) make(found, look);
      else {
        google.maps.event.trigger(panorama, 'resize');
        panorama.setPano(found.pano);
        panorama.setPov({ heading: look.heading, pitch: look.pitch });
        panorama.setZoom(look.zoom);
        arrow.setPosition(point(found));
      }
      if (pin) fit(found, pin);
      return found;
    },
    hide: () => { turn += 1; split(false); },
  };
}
