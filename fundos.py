"""Papéis de parede do painel: a galeria em disco. A página escolhe, desenha e faz a miniatura."""
import os
import re
import secrets
from pathlib import Path

FOLDER = Path.home() / '.local' / 'share' / 'wallcode' / 'fundos'  # fora do ~/.cache: limpar o cache não pode apagar
FILE_MAX = 60 * 1024 * 1024  # tamanho de cada fundo (o mesmo limite do index.html)
MINI_MAX = 300 * 1024
COUNT_MAX = 30
TYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'webp': 'image/webp', 'gif': 'image/gif', 'mp4': 'video/mp4', 'webm': 'video/webm'}
IDENT = re.compile(r'[0-9a-f]{16}')
PATH = re.compile(r'/fundos/([0-9a-f]{16})(\.mini)?')


class WallpaperError(Exception):
    """Pedido recusado; a mensagem aparece na página."""


def image_type(blob: bytes) -> str | None:
    """Extensão pelo conteúdo: o nome e o tipo que a página manda não valem."""
    if blob.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if blob.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if blob.startswith((b'GIF87a', b'GIF89a')):
        return 'gif'
    if blob[:4] == b'RIFF' and blob[8:12] == b'WEBP':
        return 'webp'
    return None


def wallpaper_type(blob: bytes) -> str | None:
    if blob[4:8] == b'ftyp' and blob[8:12] not in (b'avif', b'heic', b'mif1', b'qt  '):
        return 'mp4'
    if blob.startswith(b'\x1a\x45\xdf\xa3') and b'webm' in blob[:64]:
        return 'webm'
    return image_type(blob)


def find(ident: str) -> Path | None:
    if not isinstance(ident, str) or not IDENT.fullmatch(ident):
        return None
    return next((path for kind in TYPES if (path := FOLDER / f'{ident}.{kind}').is_file()), None)


def gallery() -> list[dict]:
    """Do mais novo para o mais antigo."""
    try:
        found = [(path.stat().st_mtime_ns, path) for path in FOLDER.iterdir() if IDENT.fullmatch(path.stem) and path.suffix[1:] in TYPES]
    except OSError:
        return []
    return [{'id': path.stem, 'video': path.suffix in ('.mp4', '.webm')} for _, path in sorted(found, reverse=True)]


def save(blob: bytes, mini: bytes) -> str:
    kind = wallpaper_type(blob)
    if not kind:
        raise WallpaperError('Esse arquivo não serve: use PNG, JPEG, WebP, GIF, MP4 ou WebM.')
    if len(blob) > FILE_MAX:
        raise WallpaperError(f'O arquivo passa de {FILE_MAX // 1024 // 1024} MB.')
    if image_type(mini) != 'jpg' or len(mini) > MINI_MAX:
        raise WallpaperError('A miniatura não foi aceita.')
    if len(gallery()) >= COUNT_MAX:
        raise WallpaperError(f'A galeria já tem {COUNT_MAX} fundos. Apague um antes.')
    FOLDER.mkdir(parents=True, exist_ok=True)
    FOLDER.chmod(0o700)
    ident = secrets.token_hex(8)
    try:
        for name, data in ((f'{ident}.mini.jpg', mini), (f'{ident}.{kind}', blob)):  # o fundo por último: só aparece na galeria inteiro
            part = FOLDER / f'{ident}.part'
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'wb') as stream:
                stream.write(data)
            part.rename(FOLDER / name)
    except OSError as error:
        for path in FOLDER.glob(f'{ident}.*'):
            path.unlink(missing_ok=True)
        raise WallpaperError(f'Não deu para gravar o fundo: {error.strerror}') from error
    return ident


def delete(ident: str) -> None:
    path = find(ident)
    if not path:
        raise WallpaperError('Esse fundo não existe mais.')
    path.unlink()
    (FOLDER / f'{ident}.mini.jpg').unlink(missing_ok=True)


def read(path: str) -> tuple[bytes, str] | None:
    """Arquivo de um endereço /fundos/<id> ou /fundos/<id>.mini, com o tipo."""
    match = PATH.fullmatch(path)
    found = find(match[1]) if match else None
    if not found:
        return None
    if match[2]:
        found = FOLDER / f'{match[1]}.mini.jpg'
    try:
        return found.read_bytes(), TYPES[found.suffix[1:]]
    except OSError:
        return None
