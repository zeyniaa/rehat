'use strict';

const $ = id => document.getElementById(id);
const TYPES = {sick_letter:'Sick leave letter',health_letter:'Health certificate',visit_letter:'Visit confirmation',prescription:'Prescription',referral:'Referral',receipt:'Receipt',blank_form:'Blank form',other:'Other document',unknown:'Unidentified'};
const CRITERIA = {image_readable:'Image readability',document_type:'Document type',patient_name:'Patient identity',issuer_present:'Issuing doctor or facility',sick_statement:'Illness or rest statement',dates_valid:'Complete and valid dates',date_consistency:'Rest period consistency',authorization:'Signature, QR and facility stamp',issuer_completeness:'Doctor and facility details',issuer_consistency:'Issuer consistency',issuer_supporting_details:'Administrative details',duration_reasonable:'Rest duration',issue_date_reasonable:'Issue date',no_uncertainties:'Reading clarity'};
const state = {file:null,url:null,run:null,busy:false,timer:null,retry:null,pollErrors:0,view:'upload',pane:'result',previewToken:0,pdfTask:null,pdfRenders:[]};
const mobileLayout = window.matchMedia('(max-width: 680px)');
let toastTimer;
let deleteTarget=null;
let deletePending=false;

function node(tag,text,className) {
  const element=document.createElement(tag);
  if (text!==undefined && text!==null) element.textContent=text;
  if (className) element.className=className;
  return element;
}
function icon(name) {
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  const use=document.createElementNS('http://www.w3.org/2000/svg','use');
  use.setAttribute('href','#i-'+name);svg.setAttribute('aria-hidden','true');svg.append(use);return svg;
}
function toast(message) {
  clearTimeout(toastTimer);$('toast').textContent=message;$('toast').hidden=false;
  toastTimer=setTimeout(()=>{$('toast').hidden=true;},6500);
}
function requestError(data,status) {
  const error=new Error(typeof data?.detail==='string'?data.detail:'Request failed.');
  error.status=status;return error;
}
function errorText(error) {
  const text=error?.message || '';
  if (error?.status===413 || /maksimal 10 MB|maks\. 10 MB|berukuran maksimal|Berkas maksimal/i.test(text)) return 'The file must be no larger than 10 MB.';
  if (/maksimal berisi \d+ halaman|minimal 1 halaman|1[–-]3 halaman|tiga halaman/.test(text)) return 'This PDF page count cannot be processed.';
  if (/PDF rusak|terkunci/.test(text)) return 'This PDF is damaged, locked, or unreadable. Choose another file.';
  if (/Gunakan berkas JPG|tidak valid atau rusak/.test(text)) return 'Please use a valid JPG, PNG, WEBP, BMP, TIFF, GIF, HEIC, or PDF.';
  if (/Gambar terlalu besar|Ukuran halaman/.test(text)) return 'This image cannot be read or is too large. Choose another file.';
  if (/antrean.*penuh/i.test(text) || error?.status===429) return 'The check queue is full. Please try again shortly.';
  if (/melew.*waktu|batas waktu|waktu tunggu/.test(text)) return 'The check timed out. Please try again.';
  if (/koneksi sedang berjalan/.test(text)) return 'A connection check is already in progress.';
  if (/Jawaban model terpotong/.test(text)) return 'The model response exceeded the output limit. No document verdict was produced. Please try again.';
  if (/tidak sesuai|belum sesuai format|Struktur jawaban|Jawaban model/.test(text)) return 'The model response could not be processed. Please try again.';
  if (/belum dapat dihubungi|Konfigurasi layanan|Model baseline/.test(text)) return 'The check service is unavailable. Please try again.';
  if (error?.status===404) return 'This result is no longer available.';
  if (error?.status===401 || error?.status===403) return 'The server could not authorize this request. Refresh the page and try again.';
  if (error?.status===409) return 'This document is still being processed. Please wait.';
  if (error?.status===422) return 'This file could not be read. Please choose a valid JPG, PNG, or PDF.';
  return 'The request could not be completed. Please try again.';
}
async function api(path,options={}) {
  const response=await fetch(path,{...options,headers:{'X-Medika-Request':'dashboard',...options.headers}});
  const data=await response.json().catch(()=>null);
  if (!response.ok || !data) throw requestError(data,response.status);
  return data;
}
function setView(view) {
  state.view=view;$('intake').hidden=view==='result';$('result-view').hidden=view!=='result';
  document.body.dataset.view=view;
  $('file-context').hidden=view!=='result';$('result-actions').hidden=view!=='result';
  $('upload-controls').hidden=view!=='upload';$('result-progress').hidden=view!=='processing';
}
function setBusy(busy) {
  state.busy=busy;$('app').setAttribute('aria-busy',String(busy));
  ['change-file','dropzone','add-file','delete-run','replace-file'].forEach(id=>{$(id).disabled=busy;});
}
function choosePane(pane) {
  if (pane==='document'&&!mobileLayout.matches) pane='result';
  state.pane=pane;document.body.dataset.pane=pane;
  document.querySelectorAll('[data-pane-choice]').forEach(button=>{
    const selected=button.dataset.paneChoice===pane;
    button.setAttribute('aria-selected',String(selected));button.tabIndex=selected?0:-1;
  });
  $('result-panel').hidden=pane!=='result';$('ocr-panel').hidden=pane!=='ocr';
  $('file-preview').hidden=mobileLayout.matches&&pane!=='document';
  $('file-preview').setAttribute('role',mobileLayout.matches?'tabpanel':'region');
  $('file-preview').setAttribute('aria-labelledby',mobileLayout.matches?'pane-tab-document':'preview-title');
  $('analysis-content').hidden=mobileLayout.matches&&pane==='document';
}
function clearRetry() {
  state.retry=null;$('retry-box').hidden=true;$('result-retry-box').hidden=true;
}
function retry(message,action) {
  state.retry=action;
  const result=state.view==='result';
  $(result?'result-retry-message':'retry-message').textContent=message;
  $(result?'result-retry-box':'retry-box').hidden=false;
}
function progress(stage) {
  clearRetry();setView('processing');
  const uploading=stage==='uploading';document.body.dataset.phase=uploading?'uploading':'checking';
  const messages={uploading:'Uploading document',queued:'Waiting for processing',reading:'Preparing document',analyzing:'Checking document',checking:'Preparing result'};
  $('progress-title').textContent=messages[stage]||messages.queued;
  $('progress-note').textContent='Please wait.';
  $('progress-filename').textContent=state.file?.name||state.run?.filename||'';
  $('file-extension').textContent=(state.file?.name.split('.').pop()||'FILE').toUpperCase();
  $('upload-percentage').hidden=true;
  $('upload-track').removeAttribute('aria-valuenow');$('upload-track').removeAttribute('aria-valuemin');$('upload-track').removeAttribute('aria-valuemax');
  $('upload-track').setAttribute('aria-label',uploading?'Uploading document':'Document check in progress');
}
function uploadProgress(event) {
  if (!event.lengthComputable || state.view!=='processing') return;
  const percentage=Math.min(100,Math.round(event.loaded/event.total*100));
  $('upload-percentage').hidden=false;$('upload-percentage').textContent=percentage+'%';
  $('upload-fill').style.width=percentage+'%';
  $('upload-track').setAttribute('aria-label','Upload progress');$('upload-track').setAttribute('aria-valuemin','0');
  $('upload-track').setAttribute('aria-valuemax','100');$('upload-track').setAttribute('aria-valuenow',String(percentage));
}
function sendFile(body) {
  return new Promise((resolve,reject)=>{
    const request=new XMLHttpRequest();request.open('POST','/api/runs');
    request.setRequestHeader('X-Medika-Request','dashboard');request.upload.addEventListener('progress',uploadProgress);
    request.onload=()=>{
      let data;try {data=JSON.parse(request.responseText);} catch {reject(requestError(null,request.status));return;}
      if (request.status<200||request.status>=300||!data?.id) reject(requestError(data,request.status));else resolve(data);
    };
    request.onerror=()=>reject(new Error('Network error'));
    request.onabort=()=>reject(new Error('Upload interrupted'));
    request.send(body);
  });
}
function disposePreview() {
  state.previewToken+=1;
  state.pdfRenders.forEach(task=>task.cancel());state.pdfRenders=[];
  if (state.pdfTask) state.pdfTask.destroy().catch(()=>{});
  state.pdfTask=null;
  if (state.url) URL.revokeObjectURL(state.url);
  state.url=null;
}
async function renderPdfPreview(file,token) {
  try {
    const pdfjs=await import('/static/pdfjs/pdf.min.mjs');
    if (token!==state.previewToken) return;
    pdfjs.GlobalWorkerOptions.workerSrc='/static/pdfjs/pdf.worker.min.mjs';
    const data=new Uint8Array(await file.arrayBuffer());
    if (token!==state.previewToken) return;
    const loading=pdfjs.getDocument({data,isEvalSupported:false,enableXfa:false,useSystemFonts:true});
    state.pdfTask=loading;
    const document=await loading.promise;
    if (token!==state.previewToken) return;
    const pages=node('div',null,'pdf-pages');
    $('preview-media').replaceChildren(pages);
    for (let index=1;index<=document.numPages;index+=1) {
      const page=await document.getPage(index);
      if (token!==state.previewToken) return;
      const original=page.getViewport({scale:1});
      const viewport=page.getViewport({scale:Math.min(2,1200/original.width)});
      const wrapper=node('div',null,'pdf-page');const canvas=node('canvas');
      canvas.width=Math.ceil(viewport.width);canvas.height=Math.ceil(viewport.height);
      canvas.setAttribute('role','img');canvas.setAttribute('aria-label',`Document page ${index} of ${document.numPages}`);
      wrapper.append(canvas,node('span',`Page ${index} of ${document.numPages}`,'pdf-page-label'));pages.append(wrapper);
      const task=page.render({canvas,canvasContext:canvas.getContext('2d',{alpha:false}),viewport});
      state.pdfRenders.push(task);await task.promise;
      state.pdfRenders=state.pdfRenders.filter(item=>item!==task);page.cleanup();
    }
  } catch (error) {
    if (token!==state.previewToken) return;
    const message=node('div',null,'preview-unavailable');
    message.append(icon('file'),node('p','The PDF preview is unavailable. Your document check will continue.'));
    const link=node('a','Download PDF','text-button');link.href=state.url;link.download=file.name;
    message.append(link);$('preview-media').replaceChildren(message);
  }
}
function showPreview(file) {
  disposePreview();state.url=URL.createObjectURL(file);
  const pdf=file.name.toLowerCase().endsWith('.pdf');
  $('preview-media').classList.toggle('pdf-preview',pdf);$('preview-media').scrollTop=0;
  if (pdf) {
    $('preview-media').replaceChildren(node('p','Preparing PDF preview…','preview-loading'));
    renderPdfPreview(file,state.previewToken);
  } else {
    const preview=node('img');preview.src=state.url;preview.alt='Uploaded document';
    preview.onerror=()=>{
      const message=node('div',null,'preview-unavailable');
      message.append(icon('file'),node('p','Browser preview is unavailable for this image format. Your document check will continue.'));
      $('preview-media').replaceChildren(message);
    };
    $('preview-media').replaceChildren(preview);
  }
}
async function selectFile(file) {
  if (!file||state.busy) return;
  const extension=file.name.split('.').pop().toLowerCase();
  if (!['jpg','jpeg','jfif','png','webp','bmp','tif','tiff','gif','heic','heif','pdf'].includes(extension)) return toast('Please use JPG, PNG, WEBP, BMP, TIFF, GIF, HEIC, or PDF.');
  if (!file.size||file.size>10*1024*1024) return toast('Choose a non-empty file no larger than 10 MB.');
  clearTimeout(state.timer);state.file=file;state.run=null;state.pollErrors=0;$('file-input').value='';
  showPreview(file);$('file-name').textContent=file.name;$('file-size').textContent=formatBytes(file.size);
  $('result-content').replaceChildren();$('ocr-text').textContent='';await upload();
}
async function upload() {
  if (!state.file||state.busy) return;
  setBusy(true);progress('uploading');$('upload-fill').style.width='0%';
  const body=new FormData();body.append('file',state.file);
  try {state.run=await sendFile(body);await poll(state.run.id);}
  catch (error) {
    setBusy(false);$('progress-title').textContent='Upload could not be completed';
    $('progress-note').textContent='No check result is available.';
    retry(errorText(error),upload);
  }
}
function schedulePoll(id) {clearTimeout(state.timer);state.timer=setTimeout(()=>poll(id),1200);}
async function poll(id) {
  setBusy(true);clearRetry();
  let run;
  try {run=await api('/api/runs/'+encodeURIComponent(id));}
  catch (error) {
    state.pollErrors+=1;
    if (state.pollErrors<3) return schedulePoll(id);
    setBusy(false);$('progress-title').textContent='Connection interrupted';$('progress-note').textContent='Your result has not been loaded yet.';
    retry('Reconnect to retrieve the existing check result.',()=>{state.pollErrors=0;return poll(id);});return;
  }
  state.run=run;state.pollErrors=0;
  if (['queued','running'].includes(run.state)) {progress(run.stage);schedulePoll(id);}
  else {setBusy(false);renderResult(run);}
}
function formatBytes(bytes) {return bytes>=1024*1024?(bytes/(1024*1024)).toFixed(1)+' MB':Math.max(1,Math.round(bytes/1024))+' KB';}
function renderConsiderations(content,result) {
  const checks=Array.isArray(result.checks)?result.checks.filter(check=>check&&typeof check==='object'):[];
  if (!checks.length) return;
  const section=node('section',null,'considerations');
  section.setAttribute('aria-label','Assessment considerations');
  section.append(node('h4','What informed this result'));
  for (const [kind,title] of [['hard_gate','Required criteria'],['weighted','Supporting criteria']]) {
    const entries=checks.filter(check=>kind==='hard_gate'?check.kind!=='weighted':check.kind==='weighted');
    if (!entries.length) continue;
    const group=node('div',null,'criteria-group');group.append(node('h5',title));
    const list=node('ul',null,'criteria-list');
    for (const check of entries) {
      const status=['pass','partial','fail'].includes(check.status)?check.status:check.passed===true?'pass':check.passed===false?'fail':'unknown';
      const row=node('li',null,'criterion '+status);row.dataset.check=check.code||'';
      const mark=node('span',null,'criterion-icon');mark.append(icon(status==='pass'?'check':status==='fail'?'x':'info'));
      const detail=node('div',null,'criterion-body');const header=node('div',null,'criterion-heading');
      const label=node('span',CRITERIA[check.code]||check.label||'Document criterion','criterion-label');
      const assessment=node('span',status==='pass'?'Met':status==='partial'?'Partially met':status==='fail'?'Not met':'Not available','criterion-status');
      header.append(label,assessment);detail.append(header);
      if (typeof check.detail==='string' && check.detail) {const evidence=node('p',check.detail,'criterion-evidence');evidence.lang='';detail.append(evidence);}
      if (typeof check.points==='number' && typeof check.max_points==='number') detail.append(node('span',`${check.points} / ${check.max_points} points`,'criterion-points'));
      row.append(mark,detail);list.append(row);
    }
    group.append(list);section.append(group);
  }
  content.append(section);
}
function renderResult(run) {
  clearRetry();setView('result');choosePane('result');document.body.dataset.phase='result';
  const failed=run.state==='failed';const result=run.result||{};const fields=result.fields||{};
  const status=failed?'failed':result.status;
  // The server owns the verdict and score; document type is a separate field.
  const passed=typeof result.passed==='boolean'?result.passed:status==='pass'?true:status==='fail'?false:null;
  $('output-title').textContent=failed?'Unable to process document':status==='needs_review'?'Document needs review':'Document checked';
  $('file-name').textContent=run.filename||state.file?.name||'Document';
  $('file-size').textContent=[run.mime==='application/pdf'?'PDF':state.file?.name.split('.').pop().toUpperCase(),run.pages?run.pages+(run.pages===1?' page':' pages'):null,run.size?formatBytes(run.size):null].filter(Boolean).join(' · ');
  $('result-panel').dataset.result=status||'needs_review';
  $('result-badge').className='result-badge '+(status||'needs_review');
  $('result-badge').textContent=failed?'Service issue':status==='needs_review'?'Needs review':passed===true?'Passed':passed===false?'Not passed':'Unavailable';
  const content=$('result-content');content.replaceChildren();content.scrollTop=0;
  const heading=node('div',null,'decision-line');const mark=node('span',null,'decision-icon');
  mark.append(icon(failed?'info':passed===true?'check':passed===false?'x':'info'));
  const title=failed?'Processing failed':status==='needs_review'?'Needs review':passed===true?'Passed checks':passed===false?'Did not pass checks':'Result unavailable';
  heading.append(mark,node('h3',title));content.append(heading);
  if (!failed) {
    const metadata=node('div',null,'result-metadata');
    const vsig=result.verification_signals||{};
    const qr=vsig.qr_decode;
    const dir=vsig.directory_lookup;
    if (TYPES[fields.document_type]) metadata.append(node('span',TYPES[fields.document_type],'document-type'));
    if (typeof result.score==='number') {
      metadata.append(node('span',`Score ${result.score}/${typeof result.max_score==='number'?result.max_score:100}`));
      if (typeof result.threshold==='number') metadata.append(node('span',`Threshold ${result.threshold}`));
    }
    if (qr&&qr.detected) {
      metadata.append(node('span',qr.domain?`QR decoded (${qr.domain})`:'QR decoded'));
    }
    if (dir&&dir.facility_status) {
      const rec=dir.matched_record;
      const refText=dir.facility_status==='matched'&&rec?`Registry: ${rec.official_name}`
        :dir.facility_status==='matched_live'&&rec?`Adaptive registry: ${rec.official_name}`
        :dir.facility_status==='city_mismatch'&&rec?`City mismatch (official: ${rec.city||rec.province})`
        :dir.facility_status==='matched_name_only'&&rec?`Registry name match: ${rec.official_name}`
        :'Registry: unverified';
      metadata.append(node('span',refText));
    }
    content.append(metadata);
    if (fields.summary) {const summary=node('p',fields.summary,'source-summary');summary.lang='';content.append(summary);}
    const reason=(result.reasons||[]).find(value=>typeof value==='string'&&value!==fields.summary);
    if (reason) {const paragraph=node('p',reason,'source-reason');paragraph.lang='';content.append(paragraph);}
    if (!fields.summary&&!reason) content.append(node('p','The server has completed this document check.'));
    renderConsiderations(content,result);
  } else {
    content.append(node('p',errorText(new Error(run.error||''))));
    retry('A processing error is separate from the document verdict.',upload);
  }
  $('ocr-text').textContent=run.ocr_text||fields.transcribed_text||'No extracted text is available.';
  $('ocr-panel').querySelector('.ocr-scroll').scrollTop=0;
  $('delete-run').hidden=!run.id;
}
function reset() {
  clearTimeout(state.timer);disposePreview();
  state.url=null;state.file=null;state.run=null;state.pollErrors=0;clearRetry();setBusy(false);setView('upload');choosePane('result');
  document.body.dataset.phase='upload';$('file-input').value='';$('preview-media').replaceChildren();$('result-content').replaceChildren();$('ocr-text').textContent='';$('delete-run').hidden=true;
}
async function checkConnection() {
  $('check-connection').disabled=true;
  try {
    const provider=await api('/api/provider/check',{method:'POST'});
    $('connection-notice').hidden=!!provider.ready;
    $('connection-message').textContent='The check service is currently unavailable.';
  } catch (error) {
    $('connection-notice').hidden=false;
    $('connection-message').textContent='Unable to connect to the server.';
  } finally {$('check-connection').disabled=false;}
}
['dropzone','add-file','change-file','replace-file'].forEach(id=>$(id).addEventListener('click',()=>{if(!state.busy)$('file-input').click();}));
$('file-input').addEventListener('change',event=>selectFile(event.target.files[0]));
['dragenter','dragover'].forEach(name=>$('dropzone').addEventListener(name,event=>{event.preventDefault();if(!state.busy)$('dropzone').classList.add('dragover');}));
['dragleave','drop'].forEach(name=>$('dropzone').addEventListener(name,event=>{event.preventDefault();$('dropzone').classList.remove('dragover');}));
$('dropzone').addEventListener('drop',event=>{if(event.dataTransfer.files.length!==1)return toast('Please add one document at a time.');selectFile(event.dataTransfer.files[0]);});
['retry-button','result-retry-button'].forEach(id=>$(id).addEventListener('click',async()=>{
  const action=state.retry;if(!action||state.busy)return;$(id).disabled=true;
  try {await action();} finally {$(id).disabled=false;}
}));
document.querySelectorAll('[data-pane-choice]').forEach(button=>button.addEventListener('click',()=>choosePane(button.dataset.paneChoice)));
document.querySelector('[role="tablist"]').addEventListener('keydown',event=>{
  if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
  const tabs=[...document.querySelectorAll('[data-pane-choice]')].filter(tab=>tab.offsetParent!==null);
  const current=tabs.indexOf(document.activeElement);if(current<0)return;
  event.preventDefault();
  const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(current+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;
  choosePane(tabs[next].dataset.paneChoice);tabs[next].focus();
});
mobileLayout.addEventListener('change',()=>choosePane(state.pane));
$('check-connection').addEventListener('click',checkConnection);
$('delete-run').addEventListener('click',()=>{
  if(!state.run?.id||state.busy||$('delete-dialog').open)return;
  deleteTarget=state.run.id;
  $('delete-filename').textContent=state.run.filename||state.file?.name||'Uploaded file';
  $('delete-error').hidden=true;
  $('delete-dialog').showModal();
  $('delete-cancel').focus({preventScroll:true});
});
function closeDeleteDialog() {
  if(!deletePending)$('delete-dialog').close();
}
['delete-close','delete-cancel'].forEach(id=>$(id).addEventListener('click',closeDeleteDialog));
$('delete-dialog').addEventListener('cancel',event=>{
  if(deletePending)event.preventDefault();
});
$('delete-dialog').addEventListener('keydown',event=>{
  if(event.key!=='Tab')return;
  const buttons=[...$('delete-dialog').querySelectorAll('button:not(:disabled)')];
  const first=buttons[0],last=buttons[buttons.length-1];
  if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}
  else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}
});
$('delete-dialog').addEventListener('click',event=>{
  if(event.target!==$('delete-dialog'))return;
  const bounds=$('delete-dialog').getBoundingClientRect();
  if(event.clientX<bounds.left||event.clientX>bounds.right||event.clientY<bounds.top||event.clientY>bounds.bottom)closeDeleteDialog();
});
$('delete-dialog').addEventListener('close',()=>{
  deleteTarget=null;
  $('delete-error').hidden=true;
});
$('delete-confirm').addEventListener('click',async()=>{
  if(deletePending||state.busy||!$('delete-dialog').open)return;
  if(!deleteTarget||deleteTarget!==state.run?.id){closeDeleteDialog();return;}
  deletePending=true;setBusy(true);
  $('delete-dialog').setAttribute('aria-busy','true');
  ['delete-confirm','delete-cancel','delete-close'].forEach(id=>{$(id).disabled=true;});
  $('delete-confirm').textContent='Deleting…';$('delete-error').hidden=true;
  try {
    await api('/api/runs/'+encodeURIComponent(deleteTarget),{method:'DELETE'});
    $('delete-dialog').close();reset();$('add-file').focus({preventScroll:true});
  } catch(error) {
    $('delete-error').textContent=errorText(error);$('delete-error').hidden=false;
  } finally {
    deletePending=false;setBusy(false);
    $('delete-dialog').setAttribute('aria-busy','false');
    ['delete-confirm','delete-cancel','delete-close'].forEach(id=>{$(id).disabled=false;});
    $('delete-confirm').textContent='Delete file';
  }
});
window.addEventListener('beforeunload',()=>{if(state.url)URL.revokeObjectURL(state.url);clearTimeout(state.timer);});
checkConnection();
