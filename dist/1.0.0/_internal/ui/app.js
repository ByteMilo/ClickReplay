const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];let state={},selectedId=null,contextId=null,dialogMode=null,timelineEditing=false;
function act(name,value){if(window.pywebview?.api)window.pywebview.api.action(name,value)}function valueOf(id){return $('#'+id).value}function refresh(){act('refresh')}
function renderState(s){state=s||{};renderPrivacyNotice(state.privacyNoticeRequired);renderWindowControls();selectedId=state.selected||null;const version=$("#app-version");if(version)version.textContent="v"+(state.appVersion||"1.0.0");const duration=$('#macro-duration');duration.hidden=state.duration==null;duration.textContent=state.duration==null?'':`Duration ${state.duration} s`;const shortcut=$('#shortcut-button');shortcut.title=state.hotkey?`Change shortcut (${state.hotkey})`:'Set shortcut';shortcut.setAttribute('aria-label',shortcut.title);$('#title').textContent=state.title||'Select a recording';$('#status').textContent=state.status||'';$('#countdown').value=state.countdown??3;$('#repeat').value=state.repeat??1;$('#interval').value=state.interval??0;$('#size').value=state.size||'Standard';$('#shortcut-toggle').classList.toggle('on',!!state.shortcuts);$('#shortcut-toggle').setAttribute('aria-checked',String(!!state.shortcuts));$('#guides-toggle').classList.toggle('on',!!state.referenceEnabled);$('#guides-toggle').setAttribute('aria-checked',String(!!state.referenceEnabled));$('#stop-btn').disabled=!(state.recording||state.playing);$('#play-btn').disabled=!(state.actions||[]).length||state.playing||state.recording;$('#play-btn').style.opacity=$('#play-btn').disabled?'.5':'1';$('#play-btn').querySelector('span').textContent=state.playing?'Running…':'Run workflow';$('#play-btn').querySelector('kbd').textContent='F9';$('#warning').textContent=state.warning||'';$('#warning').classList.toggle('hidden',!state.warning);$('#event-count').textContent=`${(timelineEditing?(state.actions||[]):summarizeActions(state.actions||[])).length} ${timelineEditing?'INPUTS':'EVENTS'}`;renderRecordings();renderTimeline();renderGuides()}
function renderRecordings() {
    const root = $('#recordings');
    root.replaceChildren();
    const items = state.recordings || [];
    updateBatchControls();
    if (!items.length) {
        const empty = document.createElement('p');
        empty.className = 'library-empty';
        empty.textContent = $('#search').value.trim() ? 'No matching recordings.' : 'No recordings yet.';
        root.append(empty);
        return;
    }

    function heading(title) {
        const node = document.createElement('h3');
        node.className = 'macro-group-heading';
        node.textContent = title;
        root.append(node);
    }

    function row(recording) {
        const el = document.createElement('div');
        el.className = 'recording' + (recording.id === selectedId ? ' selected' : '');
        el.dataset.id = recording.id;
        const body = document.createElement('div');
        body.className = 'recording-top';
        const name = document.createElement('span');
        name.className = 'recording-name';
        name.textContent = recording.name;
        const star = document.createElement('button');
        star.type = 'button';
        star.className = 'favorite-button';
        star.textContent = recording.favorite ? '★' : '☆';
        star.title = recording.favorite ? 'Remove from favorites' : 'Add to favorites';
        star.setAttribute('aria-label', `${star.title}: ${recording.name}`);
        star.setAttribute('aria-pressed', String(!!recording.favorite));
        star.onclick = event => {
            event.stopPropagation();
            act('favorite', recording.id);
        };
        if (batchMode) {
            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.checked = batchIds.has(recording.id);
            checkbox.setAttribute('aria-label', `Select ${recording.name}`);
            checkbox.onclick = event => event.stopPropagation();
            checkbox.onchange = () => toggleBatchItem(recording.id);
            body.append(checkbox);
        }
        body.append(name, star);
        el.append(body);
        el.onclick = () => batchMode ? toggleBatchItem(recording.id) : act('select', recording.id);
        el.oncontextmenu = event => {
            event.preventDefault();
            openContext(event.clientX, event.clientY, recording.id);
        };
        root.append(el);
    }

    const favorites = items.filter(recording => recording.favorite);
    if (favorites.length) {
        heading('Favorites');
        favorites.forEach(row);
    }
    const regular = items.filter(recording => !recording.favorite);
    const groups = new Map();
    for (const recording of regular) {
        const group = recording.group || '';
        if (!groups.has(group)) groups.set(group, []);
        groups.get(group).push(recording);
    }
    for (const [group, members] of [...groups].sort(([a], [b]) => a.localeCompare(b))) {
        if (state.groups?.length || favorites.length) heading(group || 'Ungrouped');
        members.forEach(row);
    }
}
function summarizeActions(events) {
    const entries = [];
    const pending = new Map();
    for (const event of events) {
        const input = event.input;
        const previous = pending.get(input);
        if (event.down === false && previous) {
            previous.duration = Math.max(0, Number(event.time) - Number(previous.time));
            previous.note = [previous.note, event.note].filter(Boolean).join(" · ");
            pending.delete(input);
            continue;
        }
        if (event.down === true && previous && event.kind === "keyboard") {
            continue; // Key repeat belongs to the same hold.
        }
        const entry = {...event, duration: null};
        entries.push(entry);
        if (event.down === true) pending.set(input, entry);
    }
    return entries;
}

function actionCaption(event) {
    const caption = event.duration == null ? event.label : event.summary;
    return event.note ? `${caption} · ${event.note}` : caption;
}

function durationLabel(event) {
    return event.duration == null ? "" : `${event.duration.toFixed(2)} s`;
}

function eventType(a){return a.kind}
function clickDurationControl(index, duration) {
    if (duration == null) return "";
    return `<label>Duration <input type="number" min="0" max="3600" step="0.0001" aria-label="Click duration in seconds" value="${duration.toFixed(4)}" data-click-duration="${index}"> s</label>`;
}
function renderTimeline(){const root=$('#timeline'),items=timelineEditing?(state.actions||[]):summarizeActions(state.actions||[]);root.classList.toggle('editing',timelineEditing);if(!items.length){root.innerHTML='<div class="empty"><div class="empty-icon" aria-hidden="true"><svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2"><rect x="5" y="7" width="35" height="29" rx="4"/><path d="M5 15h35M10 11h2m3 0h2"/><path fill="#fff" d="m24 22 18 7-8 2-3 9z"/></svg></div><b>No actions yet</b><span>Select a workflow to inspect its recorded events.</span></div>';return}const clickDurations=new Map(timelineEditing
    ? summarizeActions(items.map((event,index)=>({...event,rawIndex:index})))
        .filter(event=>event.kind==="mouse"&&event.duration!==null)
        .map(event=>[event.rawIndex,event.duration])
    : []);
root.innerHTML=items.map((a,i)=>{const prev=i?Number(items[i-1].time):0,delay=Math.max(0,Number(a.time)-prev);return `<div class="action-row"><span class="action-time">${a.time}s</span><span class="action-dot"></span><span class="action-label" title="${esc(actionCaption(a))}">${esc(actionCaption(a))}</span>${timelineEditing?"":`<span class="action-type">${durationLabel(a)||esc(eventType(a))}</span>`}${timelineEditing?`<div class="action-tools">${clickDurationControl(i,clickDurations.get(i))}<label>Wait <input type="number" min="0" step="0.01" value="${delay.toFixed(2)}" data-delay="${i}"> s</label><button title="Move up" data-move="-1" data-i="${i}">↑</button><button title="Move down" data-move="1" data-i="${i}">↓</button><button title="Edit action label" aria-label="Edit action label" data-note="${i}">✎</button><button title="Remove" class="danger" data-del="${i}">×</button></div>`:''}</div>`}).join('');root.querySelectorAll('[data-click-duration]').forEach(input=>{
    input.onchange=()=>{
        if(input.value===""||!input.reportValidity())return;
        act('timelineClickDuration',{index:Number(input.dataset.clickDuration),duration:Number(input.value)});
    };
});root.querySelectorAll('[data-delay]').forEach(el=>el.onchange=()=>act('timelineDelay',{index:Number(el.dataset.delay),delay:Number(el.value)}));root.querySelectorAll('[data-move]').forEach(el=>el.onclick=()=>act('timelineMove',{index:Number(el.dataset.i),direction:Number(el.dataset.move)}));root.querySelectorAll('[data-note]').forEach(button=>button.onclick=()=>openMetadata('label',Number(button.dataset.note)));root.querySelectorAll('[data-del]').forEach(el=>el.onclick=()=>act('timelineDelete',Number(el.dataset.del)))}
function renderGuides() {
    const list = $('#guide-list');
    const snapshot = JSON.stringify(state.referenceLines || []);
    if (list.dataset.lines === snapshot) return;
    list.dataset.lines = snapshot;
    if (activeGuidePreview?.savedPosition != null) cancelGuidePreview();
    list.replaceChildren();
    (state.referenceLines || []).forEach((guide, index) => {
        const axis = guide.orientation === 'vertical' ? 'X' : 'Y';
        const row = document.createElement('form');
        row.className = 'guide-row';
        row.innerHTML = `<label>${axis} <input type="number" step="1" required aria-label="${axis} coordinate"></label>
            <button type="submit" title="Save coordinate" aria-label="Save coordinate">✓</button>
            <button type="button" title="Remove line" aria-label="Remove line">×</button>`;
        const input = row.querySelector('input');
        input.value = guide.position;
        const target = {key: `saved:${index}:${axis}:${guide.position}`,
            orientation: guide.orientation, input, savedPosition: guide.position};
        input.addEventListener('focus', () => queueGuidePreview(target));
        input.addEventListener('input', () => queueGuidePreview(target));
        row.onsubmit = async event => {
            event.preventDefault();
            row.querySelector('[type=submit]').disabled = true;
            try {
                clearTimeout(guidePreviewTimer);
                await guidePreviewRequest;
                const result = await window.pywebview.api.action('editGuide', {
                    index, position: input.value, original: guide,
                });
                if (result?.message) activeGuidePreview = null;
                showGuideFeedback(result);
            } catch {
                showGuideFeedback('Could not update the reference line.');
            } finally {
                row.querySelector('[type=submit]').disabled = false;
            }
        };
        row.querySelector('[type=button]').onclick = () => act('removeGuide', index);
        list.append(row);
    });
}

function showTimeline(){timelineEditing=!timelineEditing;const edit=$('#edit-btn');edit.title=timelineEditing?'Done editing':'Edit raw inputs';edit.setAttribute('aria-label',edit.title);edit.setAttribute('aria-pressed',String(timelineEditing));for(const id of ['insert-keys','insert-mouse'])$('#'+id).classList.toggle('hidden',!timelineEditing);renderState(state);$('#timeline').scrollTop=0}
function openContext(x,y,id){contextId=id;const menu=$('#context-menu');menu.classList.remove('hidden');menu.style.left=Math.min(x,innerWidth-205)+'px';menu.style.top=Math.min(y,innerHeight-225)+'px'}function closeContext(){$('#context-menu').classList.add('hidden')}
function openDialog(mode,data={}){dialogMode=mode;$('#dialog-input').value=data.value||'';$('#dialog-kicker').textContent=mode==='shortcut'?'GLOBAL SHORTCUT':'RECORDING';$('#dialog-title').textContent=mode==='rename'?'Rename recording':mode==='shortcut'?'Assign shortcut':'Keyboard combination';$('#dialog-copy').textContent=mode==='shortcut'?'Use a shortcut such as Ctrl+Alt+M. Leave blank to remove it. F8, F9 and Escape are reserved.':mode==='rename'?'Choose a clear name for this workflow.':'Enter keys such as Ctrl+W or ⌃L+Shift+P.';$('#dialog-input').placeholder=mode==='shortcut'?'Ctrl+Alt+M':'Recording name';$('#dialog-submit').textContent=mode==='shortcut'?'Assign shortcut':'Save changes';$('#dialog').classList.remove('hidden');$('#dialog-input').focus();$('#dialog-input').select()}function closeDialog(){$('#dialog').classList.add('hidden')}
window.openDialog=openDialog;window.showTimeline=showTimeline;window.renderState=renderState;
$('#dialog-submit').onclick=()=>{const text=$('#dialog-input').value;if(dialogMode==='rename')act('rename',text);else if(dialogMode==='shortcut')act('shortcut',text);else if(dialogMode==='keys')act('timelineKeys',text);closeDialog()};$('#dialog-input').onkeydown=e=>{if(e.key==='Enter')$('#dialog-submit').click();if(e.key==='Escape')closeDialog()};$('#context-menu').onclick=e=>{const b=e.target.closest('button');if(!b)return;const name=b.dataset.action;closeContext();if(name==='delete')openDeleteDialog([contextId]);else if(name==='group')openMetadata('group',contextId);else if(name==='duplicate')act('duplicate',contextId);else{if(contextId!==selectedId)act('select',contextId);if(name==='edit')showTimeline();else if(name==='rename')setTimeout(()=>openDialog('rename',{value:state.title}),40);else if(name==='shortcut')setTimeout(()=>openDialog('shortcut',{value:state.hotkey}),40);else act(name)}};document.addEventListener('click',e=>{if(!e.target.closest('#context-menu'))closeContext()});document.addEventListener('keydown',e=>{if(e.key==='Escape'){if(activeGuidePreview){cancelGuidePreview();return}closeDialog();closeContext();act('stop')}if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();$('#search').focus()}if(e.key==='F8'||e.key==='F9')e.preventDefault();});$('#search').oninput=()=>act('search',$('#search').value);$('#size').onchange=()=>act('size',$('#size').value);$('#shortcut-toggle').onclick=()=>act('shortcuts',!state.shortcuts);$('#guides-toggle').onclick=()=>act('reference',!state.referenceEnabled);['countdown','repeat','interval'].forEach(id=>$('#'+id).onchange=()=>act('playback',{countdown:valueOf('countdown'),repeat:valueOf('repeat'),interval:valueOf('interval')}));
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}window.addEventListener('pywebviewready',()=>act('refresh'));


window.startPolling = async function poll() {
    try {
        await window.pywebview.api.tick();
    } catch (error) {
        console.error(error);
    } finally {
        window.setTimeout(poll, 80);
    }
};


function openMouseDialog() {
    if (!state.selected || state.recording || state.playing) return;
    $('#mouse-error').textContent = '';
    $('#mouse-dialog').showModal();
}

$('#mouse-form').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = form.querySelector('button[type="submit"], button:not([type])');
    submit.disabled = true;
    try {
        const result = await window.pywebview.api.action(
            'timelineMouse', Object.fromEntries(new FormData(form))
        );
        if (result === true) $('#mouse-dialog').close();
        else $('#mouse-error').textContent =
            typeof result === 'string' ? result : 'Select an idle recording first.';
    } catch {
        $('#mouse-error').textContent = 'Could not insert click.';
    } finally {
        submit.disabled = false;
    }
});

let metadataTarget;

function openMetadata(mode, target = selectedId) {
    if (state.playing || state.recording) return;
    const grouping = mode === 'group';
    const item = grouping ? state.recordings?.find(recording => recording.id === target)
                          : state.actions?.[target];
    if (!item || (!grouping && !selectedId)) return;
    metadataTarget = grouping ? {mode, id: target} : {mode, id: selectedId, index: target};
    const input = $('#metadata-input');
    input.maxLength = grouping ? 60 : 120;
    input.value = (grouping ? item.group : item.note) || '';
    $('#metadata-title').textContent = grouping ? 'Set macro group' : 'Edit action label';
    $('#metadata-label').textContent = grouping ? 'Group name' : 'Label';
    $('#metadata-help').textContent = grouping
        ? 'Choose an existing group or enter a new name. Leave blank to ungroup.'
        : 'Describe this step. Leave blank to remove the label.';
    $('#metadata-error').textContent = '';
    if (grouping) {
        $('#macro-groups').replaceChildren(...(state.groups || []).map(group => new Option(group)));
        input.setAttribute('list', 'macro-groups');
    } else {
        input.removeAttribute('list');
    }
    $('#metadata-dialog').showModal();
    input.select();
}

$('#metadata-form').addEventListener('submit', async event => {
    event.preventDefault();
    const submit = event.currentTarget.querySelector('[type="submit"]');
    submit.disabled = true;
    const text = $('#metadata-input').value;
    const {mode, id, index} = metadataTarget;
    try {
        const result = mode === 'group'
            ? await window.pywebview.api.action('group', {id, group: text})
            : await window.pywebview.api.action('timelineLabel', {id, index, label: text});
        if (result === true) $('#metadata-dialog').close();
        else $('#metadata-error').textContent = typeof result === 'string' ? result : 'Could not save this change.';
    } catch {
        $('#metadata-error').textContent = 'Could not save this change.';
    } finally {
        submit.disabled = false;
    }
});

for (const button of document.querySelectorAll('[data-step-target]')) {
    button.addEventListener('click', () => {
        const input = document.getElementById(button.dataset.stepTarget);
        if (button.dataset.direction === '1') input.stepUp();
        else input.stepDown();
        input.dispatchEvent(new Event('change', {bubbles: true}));
    });
}

function showGuideFeedback(result) {
    const feedback = $('#guide-feedback');
    feedback.textContent = result?.message || result || 'Could not save the reference line.';
    feedback.classList.toggle('guide-error', !result?.message);
}

async function addGuide(action, inputId) {
    const input = document.getElementById(inputId);
    const feedback = document.getElementById('guide-feedback');
    try {
        clearTimeout(guidePreviewTimer);
        if (guidePreviewRequest) await guidePreviewRequest;
        const result = await window.pywebview.api.action(action, input.value);
        if (result?.message) activeGuidePreview = null;
        feedback.textContent = result?.message || result || 'Could not add the reference line.';
        feedback.classList.toggle('guide-error', !result?.message);
    } catch {
        feedback.textContent = 'Could not add the reference line.';
        feedback.classList.add('guide-error');
    }
}

function renderWindowControls() {
    const button = $('#maximize-btn');
    button.textContent = state.maximized ? '❐' : '□';
    button.title = state.maximized ? 'Restore window' : 'Maximize window';
    button.setAttribute('aria-label', button.title);
}


$('.titlebar-drag').addEventListener('pointerdown', event => {
    if (event.button !== 0 || state.maximized) return;
    event.preventDefault();
    act('dragWindow');
});

let activeGuidePreview = null;
let guidePreviewTimer;
let guidePreviewRequest;
const guideInputs = {vertical: $('#guide-x'), horizontal: $('#guide-y')};

function queueGuidePreview(target) {
    activeGuidePreview = target;
    clearTimeout(guidePreviewTimer);
    guidePreviewTimer = setTimeout(() => {
        const {orientation, input, key} = target;
        const position = input.value;
        const isCurrent = () => activeGuidePreview === target && input.isConnected && input.value === position;
        guidePreviewRequest = Promise.resolve(guidePreviewRequest)
            .then(async () => {
                if (!isCurrent()) return;
                const result = await window.pywebview.api.action('previewGuide', {orientation, position, target: key});
                if (!isCurrent()) return;
                if (typeof result === 'string') showGuideFeedback(result);
                else $('#guide-feedback').textContent = '';
            })
            .catch(() => showGuideFeedback('Could not show the preview.'));
    }, 35);
}

function cancelGuidePreview() {
    const target = activeGuidePreview;
    activeGuidePreview = null;
    if (target?.savedPosition != null) target.input.value = target.savedPosition;
    clearTimeout(guidePreviewTimer);
    Promise.resolve(guidePreviewRequest).then(() => act('cancelGuidePreview'));
    $('#guide-feedback').textContent = '';
}

window.guidePreviewMoved = (key, orientation, position) => {
    const target = activeGuidePreview;
    if (!target || target.key !== key || target.orientation !== orientation || !target.input.isConnected) return;
    target.input.value = position;
    showGuideFeedback({message: target.savedPosition == null
        ? 'Press ＋ to save this position.'
        : 'Press ✓ or Enter to save this position.'});
};

for (const [orientation, input] of Object.entries(guideInputs)) {
    const target = {key: `new:${orientation}`, orientation, input};
    input.addEventListener('focus', () => queueGuidePreview(target));
    input.addEventListener('input', () => queueGuidePreview(target));
}

let batchMode = false;
const batchIds = new Set();
let pendingDeletion = [];

function updateBatchControls() {
    $('#batch-toggle').textContent = batchMode ? 'Done' : 'Select';
    $('#batch-toggle').setAttribute('aria-pressed', String(batchMode));
    $('#batch-all').classList.toggle('hidden', !batchMode);
    $('#batch-all').disabled = !(state.recordings || []).length;
    $('#batch-delete').classList.toggle('hidden', !batchMode);
    $('#batch-delete').disabled = !batchIds.size || state.recording || state.playing;
    $('#batch-delete').textContent = `Delete (${batchIds.size})`;
}

function toggleBatchItem(id) {
    if (batchIds.has(id)) batchIds.delete(id);
    else batchIds.add(id);
    const row = [...$('#recordings').children].find(node => node.dataset.id === id);
    if (row) row.querySelector('input[type="checkbox"]').checked = batchIds.has(id);
    updateBatchControls();
}

$('#batch-toggle').onclick = () => {
    batchMode = !batchMode;
    if (!batchMode) batchIds.clear();
    renderRecordings();
};
$('#batch-all').onclick = () => {
    for (const recording of state.recordings || []) batchIds.add(recording.id);
    renderRecordings();
};
$('#batch-delete').onclick = () => openDeleteDialog([...batchIds]);

function openDeleteDialog(ids) {
    if (state.recording || state.playing || !ids.some(Boolean)) return;
    pendingDeletion = [...new Set(ids.filter(Boolean))];
    const count = pendingDeletion.length;
    const name = (state.recordings || []).find(item => item.id === pendingDeletion[0])?.name;
    $('#delete-title').textContent = count === 1 ? 'Delete recording?' : `Delete ${count} recordings?`;
    $('#delete-copy').textContent = count === 1 && name
        ? `“${name}” will be removed from your list.`
        : 'The selected recording or recordings will be removed from your list.';
    $('#delete-error').textContent = '';
    $('#delete-dialog').showModal();
}
$('#delete-cancel').onclick = () => $('#delete-dialog').close();
$('#delete-form').onsubmit = async event => {
    event.preventDefault();
    const submit = event.currentTarget.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
        const result = await window.pywebview.api.action('deleteBatch', pendingDeletion);
        if (result !== true) {
            $('#delete-error').textContent = typeof result === 'string' ? result : 'No recordings were deleted.';
            return;
        }
        for (const id of pendingDeletion) batchIds.delete(id);
        $('#delete-dialog').close();
        renderRecordings();
    } catch {
        $('#delete-error').textContent = 'Could not delete the recordings.';
    } finally {
        submit.disabled = false;
    }
};

function renderPrivacyNotice(required) {
    const dialog = $('#privacy-notice');
    if (required && !dialog.open) dialog.showModal();
    if (required === false && dialog.open) dialog.close();
}
$('#privacy-notice').oncancel = event => event.preventDefault();
$('#privacy-accept').onclick = async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
        const saved = await window.pywebview.api.action('acknowledgePrivacy');
        $('#privacy-error').hidden = saved === true;
    } catch {
        $('#privacy-error').hidden = false;
    } finally {
        button.disabled = false;
    }
};
