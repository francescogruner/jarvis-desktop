"""Navigazione locale su comandi disegnati con testo, senza coordinate del modello."""
import io
import re
import unicodedata
from dataclasses import dataclass

# Solo visualizzatori: in un browser «Avanti» può autorizzare un ordine e
# in un editor un clic sul disegno può modificare il documento.
_LETTORI = {
    'sumatrapdf', 'acrord32', 'acrobat', 'pdfxedit', 'pdfxcview', 'foxitpdfreader',
    'windjview', 'okular', 'xpsrchvw', 'microsoft.photos', 'photos', 'imageglass',
    'irfanview', 'i_view64', 'i_view32', 'honeyview',
}
_PLAYER = {'vlc', 'mpc-hc', 'mpc-hc64', 'mpc-be', 'mpc-be64', 'wmplayer',
           'microsoft.media.player', 'music.ui', 'video.ui', 'mpv'}
_RISCHIO = re.compile(
    r'\b(?:pagamento|carrello|subscription|acquist\w*|prosegui|abbon\w*|licenza|'
    r'consenso|indirizzo|account|ordine|carica|upload|donazione|invia\w*|pag\w*ment\w*|'
    r'firma|password|sicurezza|identità|transazione|checkout|allega|accedi|'
    r'inoltra|inoltro|aggiorna\w*|permess\w*|accesso|modifica|registr\w*|'
    r'webcam|microfono|diretta|live|streaming|https?|www|macro|install\w*)\b', re.I)
_FRASE = re.compile(
    r'(?:(?:ehi )?jarvis[, ]+)?(?:(?:sul |nel )?(?:pc|desktop|computer|windows)[, ]+)?'
    r'(?:clicca|fai clic|fai click|premi|tocca|seleziona) '
    r'(?:(?:su|sul|sulla|il|la) )?(?:(?:pulsante|bottone|tasto) )?'
    r'(?P<nome>[^"«»“”]+|«[^«»]+»|"[^"]+"|“[^“”]+”)[.!]?')
_PREV = r'(?:(?:pagina |foto |diapositiva |immagine )?precedente|indietro|previous(?: page)?|back)'
_NEXT = r'(?:(?:pagina |foto |diapositiva |immagine )?(?:successiva|seguente)|avanti|next(?: page)?)'
_LESS = r'(?:zoom -|zoom out|riduci zoom|rimpicciolisci)'
_MORE = r'(?:zoom \+|zoom in|aumenta zoom|ingrandisci)'
_MEDIA = r'(?:riproduci|pausa|play|pause)'
_UNIT = r'(?:pagina|foto|diapositiva|immagine|page)'
_PAGINA = re.compile(r'(?P<left>'+_PREV+r') (?:'+_UNIT+r' )?(?P<n>[1-9]\d{0,3}) *(?:/|di|of) *(?P<total>[1-9]\d{0,3}) (?P<right>'+_NEXT+r')')
_ZOOM = re.compile(r'(?P<left>'+_LESS+r') (?:(?:scala|zoom|scale) )?(?P<n>[1-9]\d{0,2}) *% (?P<right>'+_MORE+r')')
_MUSICA = re.compile(r'(?:precedente|previous) (?P<center>'+_MEDIA+r') (?:successivo|next)')
_TIME = re.compile(r'(?:\d{1,2}:)?\d{1,2}:[0-5]\d */ *(?:\d{1,2}:)?\d{1,2}:[0-5]\d')


def normal(s):
    s = unicodedata.normalize('NFKC', s).casefold().replace('−', '-')
    s = re.sub(r'\bzoom\s*(?:più|\+)', 'zoom +', s)
    s = re.sub(r'\bzoom\s*(?:meno|-)', 'zoom -', s)
    return ' '.join(s.split())


def intento(goal):
    if not isinstance(goal, str) or len(goal) > 125 or not goal.isprintable():
        return None
    m = _FRASE.fullmatch(normal(goal).rstrip('.!'))
    if not m:
        return None
    name = m['nome'].strip('«»"“”')
    for kind, pattern, direction in (
        ('pagina', _PREV, -1), ('pagina', _NEXT, 1), ('zoom', _LESS, -1),
        ('zoom', _MORE, 1), ('media', _MEDIA, 0)
    ):
        if re.fullmatch(pattern, name):
            return kind, name, direction
    return None


def ammessa(app, title, intent):
    if not intent or not title or _RISCHIO.search(normal(title)):
        return False
    return isinstance(app,str) and app.casefold() in (_PLAYER if intent[0]=='media' else _LETTORI)


@dataclass(frozen=True)
class Bersaglio:
    kind: str
    label: str
    x: int
    y: int
    value: int
    total: int
    direction: int

    def coerente(self, other):
        return bool(other and self.kind == other.kind and self.label == other.label
                    and self.value == other.value and self.total == other.total
                    and self.direction == other.direction and self.vicino(other))

    def vicino(self, other):
        return abs(self.x-other.x) <= 4 and abs(self.y-other.y) <= 4

    def verificato(self, other):
        if not other or self.kind != other.kind or not self.vicino(other):
            return False
        if self.kind == 'media':
            return other.label == opposto(self.label)
        if self.kind == 'pagina':
            return self.total == other.total and other.value == self.value + self.direction
        return (other.value-self.value) * self.direction > 0


def opposto(label):
    return {'riproduci':'pausa', 'pausa':'riproduci', 'play':'pause', 'pause':'play'}[label]


def righe(im, words):
    if not words or len(words) > 1500:
        return []
    lines = []
    for raw, x, y, w, h in sorted(words, key=lambda a:a[2]+a[4]/2):
        text = normal(raw)
        if not text or not (x>=0 and y>=0 and w>=1 and h>=1 and x+w<=im.width and y+h<=im.height):
            return []
        cy = y+h/2
        if not lines or abs(lines[-1][0][1] - cy) > max(3, h*.46):
            lines.append([])
        lines[-1].append((x, cy, text, y, x+w, y+h))
    return [sorted(line) for line in lines]


def rettangolo(im, line, index, stop):
    """Etichetta intera con margini interni uniformi e stacco netto sui due bordi."""
    boxes = line[index:stop]
    left, top = int(boxes[0][0]), int(min(b[3] for b in boxes))
    right, bottom = int(boxes[-1][4]), int(max(b[5] for b in boxes))
    h = bottom-top
    if not (10<=h<=70 and h*1.1<=right-left<=h*17):
        return None
    if any(b[0]-a[4]>h for a,b in zip(boxes,boxes[1:])):
        return None
    xs = [left-max(3,h//4), (left+right)//2, right+max(3,h//4)]
    if not (xs[0]>=5 and xs[-1]<im.width-5 and top>=6 and bottom<im.height-6):
        return None
    py = max(3, h//5)
    sample = im.getpixel
    if top<=py or bottom+py>=im.height:
        return None
    color = sample((xs[0],top-py))
    def diff(x,y):
        return max(abs(c-d) for c,d in zip(sample((x,y)),color))
    for start, direction in ((top-py,-1),(bottom+py,1)):
        edge = None
        for n in range(0,3*h):
            y=start+n*direction
            if y<1 or y>=im.height-1:
                return None
            delta = [diff(x,y) for x in xs]
            if min(delta) >= 38:
                edge=n
                break
            if max(delta)>25:
                return None
        if edge is None or edge<2:
            return None
    center = (left+right)//2, (top+bottom)//2
    if not (8<=center[0]<im.width-8 and 8<=center[1]<im.height-8):
        return None
    return center

def trova(im, words, intent, vietato, rischio, *, dopo=False):
    """I dati del modello non sono un ingresso. Niente clic su testo isolato."""
    kind, label, direction = intent
    if dopo and kind == 'media':
        label = opposto(label)
    lines = righe(im, words)
    texts = [' '.join(x[2] for x in line) for line in lines]
    text = ' '.join(texts)
    if not text or any(p.search(text) for p in (vietato,rischio,_RISCHIO)):
        return None
    if len(re.findall(r'(?<!\w)'+re.escape(label)+r'(?!\w)',text))!=1:
        return None
    if kind=='media' and sum(bool(_TIME.fullmatch(t)) for t in texts)!=1:
        return None
    pattern = {'pagina':_PAGINA, 'zoom':_ZOOM, 'media':_MUSICA}[kind]
    candidates = [(m,line) for line,t in zip(lines,texts) if (m:=pattern.fullmatch(t))]
    if len(candidates)!=1:
        return None
    m,line = candidates[0]
    group = 'left' if direction<0 else 'right' if direction>0 else 'center'
    if m[group] != label:
        return None
    n = int(m['n']) if kind!='media' else 0
    total = int(m['total']) if kind=='pagina' else 0
    if kind=='pagina':
        # «Avanti» senza indicazione di pagina può essere un'autorizzazione.
        if not re.search(r'\b'+_UNIT+r'\b',m[0]) or n>total or (not dopo and not 1<=n+direction<=total):
            return None
    if kind=='zoom' and not (10<=n<=900):
        return None
    # Mappa gli intervalli del testo OCR alle scatole delle parole originali.
    spans = {}
    i=0
    for j,b in enumerate(line):
        spans[i] = j
        i += len(b[2])+1
    spans[i] = len(line)
    x1, x2 = m.span(group)
    if x1 not in spans or x2+1 not in spans:
        return None
    pt = rettangolo(im, line, spans[x1], spans[x2+1])
    # Solo barre periferiche del lettore, mai una scritta al centro del documento.
    if not pt or im.height*.22 < pt[1] < im.height*.78:
        return None
    return Bersaglio(kind,label,*pt,n,total,direction)


async def parole(im):
    """OCR di Windows solo in memoria. Se mancano i pacchetti, resta la verifica manuale."""
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        return []
    png = io.BytesIO()
    im.save(png, 'PNG')
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    bitmap = None
    try:
        writer.write_bytes(png.getvalue())
        await writer.store_async()
        await writer.flush_async()
        writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()
        result = await engine.recognize_async(bitmap)
        words = []
        for line in result.lines:
            for word in line.words:
                r = word.bounding_rect
                words.append((word.text, r.x, r.y, r.width, r.height))
        return words
    finally:
        if bitmap is not None:
            bitmap.close()
        writer.close()
        stream.close()

def monitor_windows():
    """Rettangoli fisici, senza catture o attivazione del puntatore."""
    import ctypes as c
    from ctypes import wintypes as w
    display = []
    cb = c.WINFUNCTYPE(w.BOOL,w.HANDLE,w.HDC,c.POINTER(w.RECT),w.LPARAM)

    @cb
    def visita(handle,hdc,rect,data):
        r = rect.contents
        display.append((r.left,r.top,r.right-r.left,r.bottom-r.top))
        return True

    if c.windll.user32.EnumDisplayMonitors(None,None,visita,0):
        return display
    return []


def condiviso(occhi,snap,im,target):
    """Il client e il bersaglio devono comparire nel video già condiviso.

    Il browser non dà l'ID del monitor di Windows. Si verifica la corrispondenza
    dei pixel nella posizione ricavata dalla geometria fisica, anche sul secondo
    monitor. In caso di discordanza o video assente rimane la proposta manuale.
    """
    from PIL import Image, ImageChops, ImageStat
    if not occhi.active or not occhi.frames:
        return False
    ts, jpeg = occhi.frames[-1]
    if not 0 <= occhi.now()-ts <= 2.5:
        return False
    try:
        with Image.open(io.BytesIO(jpeg),formats=['JPEG']) as frame:
            if frame.width>1600 or frame.height>980:
                return False
            video = frame.convert('RGB')
        x,y = snap['left'],snap['top']
        w,h = snap['clientWidth'],snap['clientHeight']
        monitors = [r for r in monitor_windows() if r[0]<=x and r[1]<=y
                    and x+w<=r[0]+r[2] and y+h<=r[1]+r[3]]
        if len(monitors)!=1:
            return False
        left,top,mw,mh = monitors[0]
        # Studio invia un massimo di due monitor affiancati da 800 px.
        # Una singola sorgente di Studio o Desktop non supera mai 1440 px.
        area = 800 if video.width==1600 else video.width
        scale = min(area/mw,video.height/mh)
        px,py = round((x-left)*scale),round((y-top)*scale)
        width,height = round(w*scale),round(h*scale)
        if min(width,height)<100:
            return False
        previsto = im.resize((width,height),Image.Resampling.BILINEAR)
        cx,cy = round(target.x*width/im.width),round(target.y*height/im.height)
        ritaglio = (max(0,cx-44),max(0,cy-20),min(width,cx+44),min(height,cy+20))
        if max(hi-lo for lo,hi in previsto.crop(ritaglio).getextrema())<50:
            return False
        for offset in range(0,video.width,area):
            reale = video.crop((offset+px,py,offset+px+width,py+height))
            delta = ImageChops.difference(previsto,reale)
            if (max(ImageStat.Stat(delta).mean)<12 and
                max(ImageStat.Stat(delta.crop(ritaglio)).mean)<24):
                return True
    except (OSError,ValueError,TypeError,AttributeError,ZeroDivisionError):
        return False
    return False


def ocr_disponibile():
    try:
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
        return OcrEngine.try_create_from_user_profile_languages() is not None
    except Exception:
        return False


class PermessoRapido:
    """Autorizzazione volatile legata a una sessione e a un monitor condiviso."""
    def __init__(self,agent,emit,locale):
        self.agent = agent
        self.emit = emit
        self.locale = locale
        self.ocr = None
        self.reset()

    def reset(self):
        if getattr(self,'timer',None):
            self.timer.cancel()
        self.timer = None
        self.monitor = self.richiesto = False
        if self.agent.rapido:
            self.agent.rapido = False
            self.agent.stop()
        self.stato = None

    def consentito(self):
        piano = self.agent.m
        return (self.richiesto and self.monitor and self.locale()
                and self.agent.drive is True and not getattr(self.agent,'ponte',False)
                and not piano.cloud and not getattr(piano.alt or piano.local,'cloud',False)
                and piano.occhi.active)

    async def aggiorna(self, richiesta=None, *, monitor=None):
        import asyncio
        if richiesta is not None:
            self.richiesto = richiesta is True
        if monitor is not None:
            self.monitor = monitor is True
        occhi = self.agent.m.occhi
        ok = self.consentito()
        if ok and self.ocr is None:
            self.ocr = ocr_disponibile()
        fresco = occhi.frames and 0 <= occhi.now()-occhi.frames[-1][0] <= 2.5
        attivo = bool(ok and self.ocr and fresco)
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if attivo:
            self.timer = asyncio.get_running_loop().call_later(
                2.51 - (occhi.now()-occhi.frames[-1][0]), self._scadenza)
        if self.agent.rapido and not attivo:
            self.agent.stop()
        self.agent.rapido = attivo
        if attivo:
            msg = 'Clic rapido attivo · Solo navigazione verificata con OCR locale.'
        elif ok and not self.ocr:
            msg = 'OCR di Windows non disponibile. I clic richiedono conferma.'
        elif ok:
            msg = 'Clic rapido sospeso. Attendo un fotogramma del monitor.'
        else:
            msg = 'Clic rapido spento.'
        if self.stato != msg:
            precedente, self.stato = self.stato, msg
            if ok or precedente is not None:
                await self.emit('rapidoPC',msg,on=attivo)

    def _scadenza(self):
        import asyncio
        self.timer = None
        asyncio.create_task(self.aggiorna())
