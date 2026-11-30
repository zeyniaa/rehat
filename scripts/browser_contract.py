"""Verify that the UI presents server verdicts without changing their meaning."""
import copy
import json
import mimetypes
import os
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect

root=Path(__file__).resolve().parents[1]
build=Path(os.environ.get('MEDIKA_UI_STATIC',root/'static'))
original_text='KLINIK CONTOH\nSURAT KETERANGAN SAKIT\nNama: Pasien Contoh\nDokumen rekaan <img src=x onerror="window.__injected=true">\n'+('Catatan dokumen rekaan dalam bahasa Indonesia.\n'*50)
base_record={'id':'MDK-UI-TEST','filename':'contoh.png','mime':'image/png','size':53291,'pages':1,'state':'completed','stage':'completed','model':'qwen-38','ocr_text':original_text,'metrics':{'model_called':True,'total_ms':1200},'result':{'passed':False,'status':'fail','score':95,'max_score':100,'threshold':80,'fields':{'document_type':'sick_letter','summary':'Pasien Contoh memerlukan istirahat.'},'reasons':['Syarat wajib belum terpenuhi.'],'checks':[{'code':'patient_name','kind':'hard_gate','label':'Identitas pasien','passed':False,'status':'fail','detail':'Nama pasien belum dapat dicocokkan dengan teks dokumen.'},{'code':'authorization','kind':'weighted','passed':True,'status':'pass','points':35,'max_points':35,'detail':'QR/TTE dokter dan stempel fasilitas terlihat.'},{'code':'issuer_supporting_details','kind':'weighted','passed':False,'status':'partial','points':4,'max_points':7,'detail':'Nomor surat terbaca. <img src=x onerror="window.__injected=true">'}],'authenticity':'not_verified'}}
scenario={'record':copy.deepcopy(base_record),'uploads':0,'removed':False,'poll_error':False,'provider_ready':True,'delete_error':False,'delete_requests':0}
errors=[]
requests=[]
def handle(route):
    request=route.request
    path=urlsplit(request.url).path
    requests.append(request.url)
    if path=='/':
        route.fulfill(path=str(build/'index.html'),content_type='text/html');return
    if path.startswith('/static/'):
        name=path.removeprefix('/static/')
        file=build/name
        if not file.is_file():file=root/'static'/name
        route.fulfill(path=str(file),content_type=mimetypes.guess_type(str(file))[0] or 'application/octet-stream');return
    if path=='/api/provider/check':
        assert request.headers.get('x-medika-request')=='dashboard'
        route.fulfill(json={'ready':scenario['provider_ready'],'model':'qwen-38'});return
    if path=='/api/runs' and request.method=='POST':
        assert request.headers.get('x-medika-request')=='dashboard'
        assert b'name="file"' in request.post_data_buffer
        scenario['uploads']+=1
        route.fulfill(status=202,json={'id':'MDK-UI-TEST'});return
    if path=='/api/runs/MDK-UI-TEST' and request.method=='DELETE':
        assert request.headers.get('x-medika-request')=='dashboard'
        scenario['delete_requests']+=1
        if scenario['delete_error']:
            route.fulfill(status=503,json={'detail':'Service temporarily unavailable.'});return
        scenario['removed']=True;route.fulfill(json={'deleted':True});return
    if path=='/api/runs/MDK-UI-TEST':
        if scenario['poll_error']:
            route.abort();return
        route.fulfill(json=scenario['record']);return
    raise AssertionError(path)

with sync_playwright() as p:
    browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
    context=browser.new_context(viewport={'width':1440,'height':1000})
    context.route('http://rehat.test/**',handle)
    page=context.new_page()
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('dialog',lambda dialog:(errors.append('Unexpected browser dialog'),dialog.dismiss()))
    page.goto('http://rehat.test',wait_until='networkidle')
    assert page.locator('#connection').count()==0
    assert page.locator('.brandbar').count()==0
    assert page.locator('#connection-notice').is_hidden()
    assert page.locator('html').get_attribute('lang')=='en'
    assert page.locator('footer').count()==0
    assert page.evaluate('document.fonts.check("14px Inter")')
    assert page.locator('.process-steps').count()==0
    assert page.locator('#motion-toggle').count()==0
    assert page.locator('.title-accent').evaluate('el=>getComputedStyle(el,"::after").backgroundColor')=='rgb(249, 178, 24)'
    assert page.locator('#intake-title').evaluate('el=>parseFloat(getComputedStyle(el).fontSize)')>=42
    assert page.locator('.hero-scene').bounding_box()['width']>=340
    assert page.locator('#add-file').evaluate('el=>getComputedStyle(el).backgroundColor')=='rgb(237, 125, 62)'
    assert page.locator('.scene-float').evaluate('el=>getComputedStyle(el).animationName')=='rehat-hero-float'
    assert page.locator('.scene-float').evaluate('el=>getComputedStyle(el).animationIterationCount')=='infinite'
    assert page.locator('.scene-float').evaluate('el=>parseFloat(getComputedStyle(el).animationDuration)')>=5
    page.wait_for_timeout(900)  # Let the entrance transition settle before measuring.
    # Both columns share the same dimensions, including a zoomed laptop viewport.
    for width,height in [(1900,1054),(1440,1000),(1268,708),(1024,768),(768,1024),(1000,500)]:
        page.set_viewport_size({'width':width,'height':height})
        card=page.locator('.intake-card').bounding_box()
        left=page.locator('.welcome-copy').bounding_box()
        art=page.locator('.hero-scene').bounding_box()
        assert abs(card['height']-left['height'])<2,(width,height,'unequal column height')
        assert abs(card['width']-left['width'])<2,(width,height,'unequal column width')
        assert abs(card['y']-left['y'])<2,(width,height,'unequal top alignment')
        assert art['x']>=left['x']-1 and art['x']+art['width']<=card['x']-16,(width,height,'art overlaps upload')
        assert card['height']<=601,(width,height,'upload too tall')
        if width>=1200:
            assert page.locator('#intake-title').evaluate('el=>parseFloat(getComputedStyle(el).fontSize)')>=54
    for width,height in [(1900,1054),(1440,1000),(1268,708),(768,1024),(390,844),(320,568),(1000,500)]:
        page.set_viewport_size({'width':width,'height':height})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth && document.documentElement.scrollHeight<=innerHeight')
        button=page.locator('#add-file').bounding_box()
        assert button['y']>=0 and button['y']+button['height']<=height,(width,height,'Add file below fold')
    page.set_viewport_size({'width':1440,'height':1000})
    page.locator('#file-input').set_input_files({'name':'wrong.txt','mimeType':'text/plain','buffer':b'fictional'})
    expect(page.get_by_role('alert')).to_have_text('Please use JPG, PNG, WEBP, BMP, TIFF, GIF, HEIC, or PDF.')
    assert scenario['uploads']==0
    scenario['record'].update(state='running',stage='analyzing',result=None)
    page.locator('#file-input').set_input_files(str(root/'samples/contoh-bukti-pembayaran.png'))
    expect(page.locator('#result-progress')).to_be_visible()
    expect(page.locator('body')).to_have_attribute('data-phase','checking')
    assert page.locator('#upload-track').get_attribute('aria-valuenow') is None
    assert page.locator('.file-animation').evaluate('el=>getComputedStyle(el).animationName')=='rehat-file-arrive'
    assert page.locator('.scene-scan').evaluate('el=>getComputedStyle(el).animationName')=='rehat-hero-scan'
    scenario['record']=copy.deepcopy(base_record)
    expect(page.get_by_role('heading',name='Did not pass checks',exact=True)).to_be_visible()
    assert page.locator('#result-badge').inner_text()=='Not passed'
    assert page.get_by_text('Score 95/100',exact=True).is_visible()
    assert page.get_by_text('Sick leave letter',exact=True).is_visible()
    assert page.locator('#ocr-text').text_content()==original_text
    assert page.locator('#result-content .source-summary').text_content()=='Pasien Contoh memerlukan istirahat.'
    assert page.locator('#ocr-text img').count()==0 and not page.evaluate('window.__injected || false')
    assert page.get_by_text('Lihat rincian',exact=True).count()==0
    assert page.locator('.criterion').count()==3
    assert page.get_by_text('Required criteria',exact=True).is_visible()
    assert page.locator('[data-check=patient_name] .criterion-evidence').text_content()=='Nama pasien belum dapat dicocokkan dengan teks dokumen.'
    assert page.locator('[data-check=authorization] .criterion-points').text_content()=='35 / 35 points'
    assert page.locator('[data-check=issuer_supporting_details] .criterion-status').text_content()=='Partially met'
    assert page.locator('.considerations img').count()==0 and not page.evaluate('window.__injected || false')
    assert 'True' not in page.locator('#result-content').inner_text()
    assert page.locator('#result-panel').evaluate('el=>el.clientHeight')>=page.locator('.workspace').evaluate('el=>el.clientHeight')-55
    assert page.locator('#file-context').is_visible()
    assert page.locator('#result-actions').is_visible()
    assert page.locator('.brand-area').bounding_box()['height']<=84
    expect(page.locator('#ocr-panel')).to_be_hidden()
    for width,height in [(1440,1000),(768,1024),(390,844),(320,568),(1000,500)]:
        page.set_viewport_size({'width':width,'height':height})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(width,height,'horizontal')
        assert page.evaluate('document.documentElement.scrollHeight<=innerHeight'),(width,height,'page scroll')
        page.get_by_role('tab',name='Extracted text',exact=True).click()
        ocr=page.locator('.ocr-scroll')
        expect(ocr).to_be_visible()
        assert ocr.evaluate('el=>el.scrollHeight>el.clientHeight')
        ocr.evaluate('el=>el.scrollTop=120')
        assert ocr.evaluate('el=>el.scrollTop')>0
        expect(page.locator('#result-panel')).to_be_hidden()
        page.get_by_role('tab',name='Check result',exact=True).click()
        assert page.get_by_role('heading',name='Did not pass checks',exact=True).is_visible()
        if height<=600:
            content=page.locator('#result-content')
            assert content.evaluate('el=>el.scrollHeight>el.clientHeight')
            content.evaluate('el=>el.scrollTop=80')
            assert content.evaluate('el=>el.scrollTop')>0
        if width<=680:
            page.get_by_role('tab',name='Document',exact=True).click()
            expect(page.locator('#file-preview')).to_be_visible()
            expect(page.locator('#analysis-content')).to_be_hidden()
            page.get_by_role('tab',name='Check result',exact=True).click()
    page.set_viewport_size({'width':1440,'height':1000})
    page.get_by_role('tab',name='Check result',exact=True).focus()
    page.keyboard.press('ArrowRight')
    expect(page.locator('#ocr-panel')).to_be_visible()
    page.keyboard.press('ArrowRight')
    expect(page.locator('#result-panel')).to_be_visible()
    page.keyboard.press('End')
    expect(page.locator('#ocr-panel')).to_be_visible()
    page.keyboard.press('Home')
    expect(page.locator('#result-panel')).to_be_visible()
    for passed,status,title in [(True,'pass','Passed checks'),(False,'needs_review','Needs review')]:
        scenario['record']=copy.deepcopy(base_record)
        scenario['record']['result'].update(passed=passed,status=status,score=12)
        page.locator('#file-input').set_input_files(str(root/'samples/contoh-bukti-pembayaran.png'))
        expect(page.get_by_role('heading',name=title,exact=True)).to_be_visible()
        assert page.locator('#result-badge').inner_text()==('Passed' if passed else 'Needs review')
        assert page.get_by_text('Score 12/100',exact=True).is_visible()
    scenario['record']=copy.deepcopy(base_record)
    scenario['record'].update(state='failed',stage='failed',result=None,error='Layanan model belum dapat dihubungi dari server Medika.')
    page.locator('#file-input').set_input_files(str(root/'samples/contoh-bukti-pembayaran.png'))
    expect(page.get_by_role('heading',name='Processing failed',exact=True)).to_be_visible()
    assert page.locator('#result-badge').inner_text()=='Service issue'
    assert page.locator('#result-retry-box').is_visible()
    scenario['record']['error']='Jawaban model terpotong setelah percobaan ulang. Tidak ada keputusan yang disimpan sebagai hasil selesai.'
    page.locator('#file-input').set_input_files(str(root/'samples/contoh-bukti-pembayaran.png'))
    expect(page.get_by_text('The model response exceeded the output limit. No document verdict was produced. Please try again.',exact=True)).to_be_visible()
    assert page.locator('#result-badge').inner_text()=='Service issue'
    scenario['record']=copy.deepcopy(base_record)
    page.locator('#result-retry-button').click()
    expect(page.get_by_role('heading',name='Did not pass checks',exact=True)).to_be_visible()
    scenario['record']['filename']='contoh <img src=x onerror="window.__injected=true">.png'
    before=scenario['uploads'];scenario['poll_error']=True
    page.locator('#file-input').set_input_files(str(root/'samples/contoh-bukti-pembayaran.png'))
    expect(page.get_by_role('heading',name='Connection interrupted',exact=True)).to_be_visible(timeout=10000)
    scenario['poll_error']=False
    page.locator('#retry-button').click()
    expect(page.get_by_role('heading',name='Did not pass checks',exact=True)).to_be_visible()
    assert scenario['uploads']==before+1,'Reconnect must not upload the file again.'
    page.get_by_role('button',name='Delete result',exact=True).click()
    dialog=page.get_by_role('dialog',name='Delete this file and result?',exact=True)
    expect(dialog).to_be_visible()
    expect(page.get_by_role('button',name='Cancel',exact=True)).to_be_focused()
    assert page.locator('#delete-filename').text_content()==scenario['record']['filename']
    assert page.locator('#delete-filename img').count()==0 and not page.evaluate('window.__injected || false')
    assert not page.locator('#change-file').evaluate('el=>{el.focus();return document.activeElement===el;}')
    assert scenario['delete_requests']==0 and not scenario['removed']
    for width,height in [(1440,1000),(1268,708),(1000,500),(390,844),(320,568)]:
        page.set_viewport_size({'width':width,'height':height})
        page.wait_for_timeout(250)
        bounds=dialog.bounding_box()
        emblem=page.locator('.delete-emblem').bounding_box()
        assert bounds['x']>=0 and bounds['x']+bounds['width']<=width
        assert emblem['y']>=0 and bounds['y']+bounds['height']<=height
        assert dialog.evaluate('el=>el.scrollWidth<=el.clientWidth')
        for selector in ['#delete-cancel','#delete-confirm']:
            button=page.locator(selector).bounding_box()
            assert button['y']>=0 and button['y']+button['height']<=height
    page.get_by_role('button',name='Cancel',exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.locator('#delete-run')).to_be_focused()
    assert scenario['delete_requests']==0
    page.locator('#delete-run').click()
    page.keyboard.press('Escape')
    expect(dialog).to_be_hidden()
    assert scenario['delete_requests']==0
    page.locator('#delete-run').click()
    page.locator('#delete-close').click()
    expect(dialog).to_be_hidden()
    assert scenario['delete_requests']==0
    page.locator('#delete-run').click()
    page.locator('#delete-confirm').focus()
    page.keyboard.press('Tab')
    expect(page.locator('#delete-close')).to_be_focused()
    scenario['delete_error']=True
    page.locator('#delete-confirm').click()
    expect(page.locator('#delete-error')).to_be_visible()
    expect(dialog).to_be_visible()
    assert scenario['delete_requests']==1 and not scenario['removed']
    assert page.locator('#result-view').is_visible()
    assert not page.locator('#delete-cancel').is_disabled()
    scenario['delete_error']=False
    page.locator('#delete-confirm').evaluate('el=>{el.click();el.click();}')
    expect(page.get_by_role('heading',name='Check a sick leave letter',exact=True)).to_be_visible()
    expect(dialog).to_be_hidden()
    expect(page.locator('#add-file')).to_be_focused()
    assert scenario['delete_requests']==2,'A double click must not send two deletion requests.'
    assert scenario['removed']
    assert page.locator('#file-context').is_hidden() and page.locator('#result-actions').is_hidden()
    scenario['provider_ready']=False
    page.reload(wait_until='networkidle')
    expect(page.locator('#connection-notice')).to_be_visible()
    scenario['provider_ready']=True
    page.locator('#check-connection').click()
    expect(page.locator('#connection-notice')).to_be_hidden()
    page.emulate_media(reduced_motion='reduce')
    assert page.locator('.brand').evaluate('el=>getComputedStyle(el).animationName')=='none'
    assert page.locator('.scene-float').evaluate('el=>getComputedStyle(el).animationName')=='none'
    assert page.locator('#motion-toggle').count()==0
    assert all(url.startswith('http://rehat.test/') for url in requests)
    assert not errors,errors
    browser.close()
print(json.dumps({'server_verdict_and_score_preserved':True,'source_text_unchanged':True,'untrusted_text_safe':True,'viewport_and_inner_scrolling':'passed','network_recovery_no_duplicate_upload':'passed','delete_confirmation':'passed','font_local':True,'javascript_errors':errors}))
