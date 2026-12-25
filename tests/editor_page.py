"""An invented page with the parts of Instagram's post editor that editor.py and posting.py use, and the answers to its last request."""

import json

ME, HANDLE = "1000", "max.example"
HTML = """<!doctype html><html lang="en"><meta charset="utf-8"><body>
<style>[role=dialog] { position: fixed; inset: 0; background: white } .frame { width: 120px; height: 120px; overflow: hidden }
.file { width: 180px; height: 120px } .whole { width: 120px; height: 80px } svg { width: 24px; height: 24px }</style>
<nav><a href="#"><svg aria-label="Home"></svg>Home</a> <a href="#" id="create"><svg aria-label="Post"></svg>Post</a></nav>
<main><a href="#"><svg aria-label="Post"></svg></a></main>
<div role="dialog" id="later"><p>Turn on Notifications</p><button> Not Now </button></div>
<script>
const crossposting = true, original = 'whole';
const show = (label, inner) => {
  document.querySelector('#editor')?.remove();
  document.body.insertAdjacentHTML('beforeend', `<div role="dialog" id="editor"><div role="dialog" aria-label="${label}">${inner}</div></div>`);
  return document.querySelector('#editor');
};
const after = (box, name, step) => { box.querySelector(name).onclick = () => setTimeout(step, 200); };
let files, whole = false;
document.querySelector('#later button').onclick = event => event.target.parentElement.remove();
document.querySelector('#create').onclick = () => {
  const input = show('Create new post', '<input type="file" multiple>').querySelector('input');
  input.onchange = () => {
    files = [...input.files];
    if (files.some(file => file.name.includes('broken'))) show('Something went wrong', '<p>This file is not supported.</p>');
    else if (files[0].name.endsWith('.mp4')) after(show('Notice', '<h2>Video posts are now shared as reels</h2><button>OK</button>'), 'button', crop);
    else setTimeout(crop, 300);
  };
};
function crop() {
  const blob = URL.createObjectURL(files[0]), video = files[0].name.endsWith('.mp4');
  const file = video ? '<video class="file"></video>' : `<div class="file" style="background-image:url(${blob})"></div>`;
  const box = show('Crop', `<div class="frame">${file}</div><button id="crop"><svg aria-label="Select crop"></svg></button><div id="shapes"></div><div role="button" id="next">Next</div>`);
  box.querySelector('#crop').onclick = () => {
    box.querySelector('#shapes').innerHTML = '<div role="button">Original Photo outline icon</div><div role="button">1:1 Crop square icon</div>';
    box.querySelector('#shapes div').onclick = () => { whole = true; box.querySelector('.file').classList.add(original); };
  };
  after(box, '#next', () => after(show('Edit', '<p>Filters</p><div role="button" id="next">Next</div>'), '#next', compose));
}
async function compose() {
  const box = show('Create new post', `<span>max.example</span><div role="button" id="share">Share</div>
    <div role="textbox" contenteditable="true" aria-label="Add a caption..." style="white-space:pre-wrap;width:400px;min-height:60px"><p><br></p></div>
    <label>Add AI label <input type="checkbox" role="switch" aria-label="Add AI label"></label><div id="places"></div>`);
  box.querySelector('#share').onclick = share;
  try {
    await fetch('/api/graphql', {method: 'POST', body: 'fb_api_req_friendly_name=fetchFBCrosspostingMetadataQuery'});
  } catch { if (crossposting) return; }
  box.querySelector('#places').innerHTML = '<label>Facebook <input type="checkbox" role="switch" checked></label>';
}
async function share() {
  const box = document.querySelector('#editor'), read = node => node.nodeName === 'BR' ? '\\n' : node.childNodes.length ? [...node.childNodes].map(read).join('') : node.textContent;
  const text = read(box.querySelector('p')), ai = box.querySelector('[aria-label="Add AI label"]').checked;
  show('Sharing', '<p>Sharing</p>');
  const failed = () => show("Post couldn't be shared", '<p>Your post could not be shared. Please try again.</p><button>Try again</button>');
  if (!(await fetch('/rupload_igphoto/fb_uploader_1', {method: 'POST', body: files[0]})).ok) return failed();
  let answer;
  do {
    answer = await fetch('/api/v1/media/' + (files[0].name.endsWith('.mp4') ? 'configure_to_clips/' : files.length > 1 ? 'configure_sidecar/' : 'configure/'),
      {method: 'POST', body: JSON.stringify({text, files: files.map(file => file.name), ai, whole})});
    if (answer.status === 202) await new Promise(done => setTimeout(done, 300));
  } while (answer.status === 202);
  if (answer.ok) show('Post shared', '<p>Your post has been shared.</p><button>Done</button>'); else failed();
}
</script>"""


def shared(code="ABC_1-x", author=ME, **more):
    return 200, json.dumps({"media": {"code": code, "media_type": 1, "user": {"pk": author}, **more}, "status": "ok"})


PROCESSING = (202, json.dumps({"message": "Transcode not finished yet.", "status": "fail"}))
REFUSED = (400, json.dumps({"message": "feedback_required", "status": "fail"}))
