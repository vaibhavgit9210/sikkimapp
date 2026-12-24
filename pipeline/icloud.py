"""iCloud: sign in, list what was shot, fetch files, save finished videos back."""
import base64
import dataclasses
import datetime as dt
import math
import pathlib
import plistlib
import re

import keyring
from keyring.backends import null as no_keyring
from pyicloud import PyiCloudService
from pyicloud import exceptions as ix
from pyicloud.services.photos.mappers import record_field_value

from . import config

# Given no password, the sign-in library goes looking for one in the system's password store. It may look
# nowhere: the only password it ever has is one handed to it. (The cloud machine has no such store at all,
# and the lookup there would end the run with an error.) The app's own key is read from the macOS Keychain
# by name in vault.py and is not touched by this.
keyring.set_keyring(no_keyring.Keyring())

# What the iPhone camera names its own files. Screenshots (PNG), screen recordings
# and media saved from chat apps are named differently and stay out of the videos.
CAMERA_FILE = re.compile(r"IMG_E?\d+\.(MOV|MP4|HEIC|JPG|JPEG)", re.I | re.ASCII)


class NeedsCode(Exception):
    """Apple wants a fresh 6-digit code and nobody supplied one."""


class NeedsPassword(Exception):
    """Apple has ended the saved sign-in, and the password that could start a new one is not kept."""


def sign_in(apple_id: str, password: str | None, session_dir: pathlib.Path, get_code, say=print):
    """Sign in, reusing the saved session. `get_code(attempt)` is only called if Apple asks.
    With no password only the saved session is used: the library then refuses to try a password
    sign-in before anything is sent to Apple, so nothing can count as a failed attempt."""
    session_dir.mkdir(parents=True, exist_ok=True)
    session_dir.chmod(0o700)            # what lands in here opens the account: this user only
    try:
        api = PyiCloudService(apple_id, password or None, cookie_directory=str(session_dir),
                              with_family=False, refresh_interval=None)
    except ix.PyiCloudFailedLoginException:
        if password:
            raise
        raise NeedsPassword() from None
    if api.requires_2fa and not password:
        raise NeedsPassword()
    if api.requires_2fa:
        if api.security_key_names:
            raise SystemExit("This Apple ID signs in with a hardware security key, which this app cannot use.")
        try:
            api.request_2fa_code()
        except ix.PyiCloudConnectionException:
            raise
        except ix.PyiCloudAPIResponseException:
            api.use_existing_trusted_device_code()
        for attempt in range(3):
            code = get_code(attempt)
            if not code:
                raise NeedsCode()
            try:
                if api.validate_2fa_code(code.strip().replace(" ", "")):
                    break
            except ix.PyiCloudTrustedDeviceChallengeRequiredException:
                api.request_2fa_code()
            say("Apple did not accept that code.")
        else:
            raise NeedsCode()
        if not api.is_trusted_session:
            api.trust_session()
    elif api.requires_2sa:
        raise SystemExit("This Apple ID uses the old two-step verification, which this app cannot use.")
    return api


@dataclasses.dataclass
class Shot:
    id: str
    name: str
    kind: str                 # "video" or "photo"
    taken: dt.datetime        # in trip time
    added: dt.datetime
    size: int
    favorite: bool
    lat: float | None
    lon: float | None
    alt: float | None
    asset: object = dataclasses.field(repr=False, compare=False, default=None)

    @property
    def day(self) -> dt.date:
        return self.taken.date()


def _location(asset):
    raw = record_field_value(asset.asset_record, "locationEnc")
    if not raw:
        return None, None, None
    try:
        if isinstance(raw, str):
            raw = base64.b64decode(raw)
        place = plistlib.loads(bytes(raw))
        lat, lon = float(place["lat"]), float(place["lon"])
        alt = float(place["alt"]) if place.get("alt") is not None else None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (alt is not None and not math.isfinite(alt)):
            return None, None, None             # also turns away "not a number"
        return lat, lon, alt
    except Exception:
        return None, None, None


def library(api):
    return api.photos.libraries["root"]


def shots_since(api, since: dt.datetime, camera_only: bool = True) -> list[Shot]:
    """Camera photos and videos added to the library since `since`, newest first."""
    shots, older = [], 0
    for asset in library(api).recently_added():
        if asset.added_date < since:
            older += 1
            if older > 20:      # the list is newest-first; a few stragglers are tolerated
                break
            continue
        if record_field_value(asset.asset_record, "isHidden") or record_field_value(asset.asset_record, "isDeleted"):
            continue
        if camera_only and not CAMERA_FILE.fullmatch(asset.filename or ""):
            continue
        lat, lon, alt = _location(asset)
        shots.append(Shot(
            id=asset.id, name=asset.filename,
            kind="video" if asset.item_type == "movie" else "photo",
            taken=asset.asset_date.astimezone(config.TZ), added=asset.added_date,
            size=asset.size or 0,
            favorite=bool(record_field_value(asset.asset_record, "isFavorite")),
            lat=lat, lon=lon, alt=alt, asset=asset))
    return shots


def fetch(api, shot: Shot, version: str, dest: pathlib.Path) -> pathlib.Path | None:
    """Download one version ("original", "medium" or "thumb") of a shot. None if iCloud has no such copy."""
    url = shot.asset.download_url(version)
    if not url:
        return None
    tmp = dest.with_suffix(dest.suffix + ".part")
    with api.photos.session.get(url, stream=True, timeout=(30, 120)) as response:
        response.raise_for_status()
        with open(tmp, "wb") as out:
            for chunk in response.iter_content(1 << 20):
                out.write(chunk)
    tmp.rename(dest)
    return dest


def save_to_photos(api, path: pathlib.Path, album: str = config.PHOTOS_ALBUM) -> str | None:
    """Put a finished video into the Photos library and then into the trip album.
    Returns "album" or "library" for where it is confirmed to be, None if iCloud did not confirm it."""
    asset = api.photos.upload(str(path))
    if asset is None:
        return None
    try:
        target = api.photos.albums.find(album) or api.photos.create_album(album)
        return "album" if target is not None and target.add_photo(asset) else "library"
    except Exception:
        return "library"


def save_to_drive(api, path: pathlib.Path, folder: str = config.DRIVE_FOLDER) -> None:
    """Put a finished video into a folder in iCloud Drive (the Files app)."""
    root = api.drive.root
    if folder not in root.dir():
        root.mkdir(folder)
        api.drive.refresh_root()
        root = api.drive.root
    with open(path, "rb") as handle:
        root.get(folder).upload(handle)
