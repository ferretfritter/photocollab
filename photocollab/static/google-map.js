// Google Maps in a page of its own, so that only this page may run Google's scripts. app.js shows it in a frame and calls
// openMap, which gives the few things it needs of a map.
window.openMap = ({ key, lat, lon, zoom, moved, failed }) => new Promise((ready) => {
  window.gm_authFailure = () => failed('Google did not accept the key of this app for this address. The owner can check the key in the Google Cloud console.');
  window.mapsLoaded = () => {
    const map = new google.maps.Map(document.getElementById('map'), { center: { lat, lng: lon }, zoom, mapTypeControl: true, streetViewControl: false, fullscreenControl: false, clickableIcons: false, gestureHandling: 'greedy' });
    let marker = null;
    const put = (at) => {
      if (marker) marker.setPosition(at);
      else {
        marker = new google.maps.Marker({ position: at, map, draggable: true, title: 'The pin' });
        marker.addListener('dragend', moved);
      }
      moved();
    };
    const plain = (at) => ({ lat: at.lat(), lon: at.lng() });
    map.addListener('click', (event) => put(event.latLng));
    ready({
      show: (place, near) => { map.setCenter({ lat: place.lat, lng: place.lon }); map.setZoom(near); },
      put: (place) => put({ lat: place.lat, lng: place.lon }),
      middle: () => plain(map.getCenter()),
      pin: () => marker && plain(marker.getPosition()),
      close: () => {},
    });
  };
  const script = document.createElement('script');
  script.src = 'https://maps.googleapis.com/maps/api/js?' + new URLSearchParams({ key, loading: 'async', callback: 'mapsLoaded', auth_referrer_policy: 'origin' });
  script.onerror = () => failed('Google Maps could not be loaded. Check the internet connection.');
  document.head.append(script);
});
