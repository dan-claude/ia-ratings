"""The emailed backup file: the backup JSON, compressed and encrypted, inside one self-contained web page.

Open the file in any browser (it works offline), type the password, press Download. Nothing is installed and
nothing leaves the computer: the page decrypts with the browser's own WebCrypto (AES-256-GCM, key from the
password by PBKDF2-SHA256) and unzips with its DecompressionStream (gzip).

The server never keeps the password, only the key derived from it (`derive`): enough to encrypt each scheduled
backup the way the password would, but useless as a password anywhere else."""
import base64
import gzip
import hashlib
import json
import os
from html import escape

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PRODUCTION_ITERATIONS = 600_000   # PBKDF2-HMAC-SHA256 rounds (the current OWASP guidance)
ITERATIONS = PRODUCTION_ITERATIONS    # what new keys use (the tests turn it down so they run fast)
SALT_BYTES = 16
MIN_PASSWORD = 12
MAX_PASSWORD = 200


class WrongPassword(Exception):
    """The data did not decrypt: wrong password (or the file was changed)."""


def derive(password: str, salt: bytes = None, iterations: int = None) -> dict:
    """The AES-256 key for a password: `{"salt", "iterations", "key"}` (bytes, int, bytes). The browser derives the
    same key from the typed password, the salt and the iteration count that are written in the file."""
    salt = salt if salt is not None else os.urandom(SALT_BYTES)
    iterations = iterations or ITERATIONS
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    return {"salt": salt, "iterations": iterations, "key": key}


def encrypt(plain: bytes, key: bytes) -> tuple[bytes, bytes]:
    """gzip then AES-256-GCM with a fresh random nonce. Returns (nonce, ciphertext)."""
    nonce = os.urandom(12)
    return nonce, AESGCM(key).encrypt(nonce, gzip.compress(plain, compresslevel=9, mtime=0), None)


def decrypt(password: str, salt: bytes, iterations: int, nonce: bytes, data: bytes) -> bytes:
    """What the page does, in Python (used by the tests). WrongPassword if it doesn't decrypt."""
    key = derive(password, salt, iterations)["key"]
    try:
        return gzip.decompress(AESGCM(key).decrypt(nonce, data, None))
    except InvalidTag as exc:
        raise WrongPassword() from exc


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


# The page. No external resources of any kind (it must work offline and can't phone home). `decryptBackup` has
# no DOM in it so it can be run and tested without a browser.
_SCRIPT = r"""
function b64(s){var bin=atob(s),out=new Uint8Array(bin.length);for(var i=0;i<bin.length;i++)out[i]=bin.charCodeAt(i);return out}
async function decryptBackup(password,p){
  var base=await crypto.subtle.importKey('raw',new TextEncoder().encode(password),'PBKDF2',false,['deriveKey']);
  var key=await crypto.subtle.deriveKey({name:'PBKDF2',salt:b64(p.salt),iterations:p.iter,hash:'SHA-256'},base,{name:'AES-GCM',length:256},false,['decrypt']);
  var gz=await crypto.subtle.decrypt({name:'AES-GCM',iv:b64(p.nonce)},key,b64(p.data));
  var stream=new Blob([gz]).stream().pipeThrough(new DecompressionStream('gzip'));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}
if(typeof module!=='undefined'){module.exports={decryptBackup:decryptBackup}}
if(typeof document!=='undefined'&&document.getElementById){
  var payload=JSON.parse(document.getElementById('payload').textContent);
  var pw=document.getElementById('pw'),go=document.getElementById('go'),msg=document.getElementById('msg'),done=document.getElementById('done');
  var run=async function(){
    msg.textContent='';msg.className='';
    if(!pw.value){msg.textContent='Type the backup password first.';msg.className='bad';return}
    go.disabled=true;msg.textContent='Unlocking…';
    try{
      var bytes=await decryptBackup(pw.value,payload),data=JSON.parse(new TextDecoder().decode(bytes)),t=data.tables||{};
      var n=function(k){return (t[k]||[]).length};
      document.getElementById('summary').textContent='Unlocked: '+n('films')+' films, '+n('users')+' people, '+n('ratings')+' ratings.';
      var a=document.getElementById('dl');
      a.href=URL.createObjectURL(new Blob([bytes],{type:'application/json'}));
      a.download=payload.name;
      msg.textContent='';done.hidden=false;pw.value='';
    }catch(e){
      msg.textContent=(e&&e.name==='OperationError')?'That password did not unlock the file. Check it and try again.':'This browser could not open the file ('+(e&&e.message||e)+'). Try a current Chrome, Edge, Firefox or Safari.';
      msg.className='bad';
    }
    go.disabled=false;
  };
  go.addEventListener('click',run);
  pw.addEventListener('keydown',function(e){if(e.key==='Enter')run()});
}
"""

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>IA Film Rater backup, {label}</title>
<style>
:root{{color-scheme:light dark}}
body{{font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;max-width:560px;margin:40px auto;padding:0 16px}}
h1{{font-size:20px;margin:0 0 4px}}p{{margin:6px 0}}.s{{font-size:14px;opacity:.75}}
input{{font:inherit;padding:6px 8px;width:260px;max-width:100%}}button,a.btn{{font:inherit;padding:7px 14px;cursor:pointer}}
.bad{{color:#b3261e}}a.btn{{display:inline-block;border:1px solid currentColor;border-radius:4px;text-decoration:none}}
</style></head><body>
<h1>IA Film Rater backup, {label}</h1>
<p class="s">This file is encrypted. Enter the backup password you set on <b>Exports and safety</b>. Nothing leaves your computer.</p>
<p><input id="pw" type="password" placeholder="Backup password" autocomplete="current-password" aria-label="Backup password"> <button id="go" type="button">Unlock</button></p>
<p id="msg" role="status"></p>
<div id="done" hidden><p id="summary"></p><p><a id="dl" class="btn" href="#">Download the backup file</a></p>
<p class="s">To use it, open the site's <b>Exports and safety</b> page and press <b>Restore</b>.</p></div>
<script id="payload" type="application/json">{payload}</script>
<script>{script}</script>
</body></html>
"""


def build_page(json_bytes: bytes, derived: dict, label: str, filename: str) -> str:
    """The self-decrypting page for one backup. `derived` comes from `derive`; `label` is a date for the title;
    `filename` is what the downloaded JSON is called."""
    nonce, data = encrypt(json_bytes, derived["key"])
    payload = json.dumps({"v": 1, "salt": _b64(derived["salt"]), "iter": derived["iterations"], "nonce": _b64(nonce),
                          "data": _b64(data), "name": filename})
    return _PAGE.format(label=escape(label), payload=payload.replace("<", "\\u003c"), script=_SCRIPT)


def read_payload(page: str) -> dict:
    """The encrypted payload written in a page (used by the tests)."""
    start = page.index('<script id="payload" type="application/json">') + len('<script id="payload" type="application/json">')
    return json.loads(page[start:page.index("</script>", start)])
