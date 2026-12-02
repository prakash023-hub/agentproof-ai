import { chromium } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
const config={url:process.env.APP_URL || 'http://127.0.0.1:8000',token:process.env.APP_TOKEN};
if(!config.token) throw new Error('Set APP_TOKEN for an isolated browser test workspace.');
const launch={headless:true};
if(process.env.CHROMIUM_PATH) launch.executablePath=process.env.CHROMIUM_PATH;
if(process.env.CHROMIUM_ARGS_FILE) launch.args=JSON.parse(fs.readFileSync(process.env.CHROMIUM_ARGS_FILE,'utf8'));
const browser=await chromium.launch(launch);
const page=await browser.newPage({viewport:{width:1440,height:1000}});
const errors=[];page.on('pageerror',e=>errors.push(e.message));
try {
 await page.goto(config.url);
 await page.getByLabel('Workspace token').fill(config.token);
 await page.getByRole('button',{name:'Connect',exact:true}).click();
 await page.getByLabel('Choose video').waitFor();
 await page.getByLabel('Choose video').setInputFiles(path.resolve('fixtures/late_text_test.mp4'));
 await page.getByRole('button',{name:'Upload video',exact:true}).click();
 await page.getByRole('heading',{name:'late_text_test.mp4',exact:true}).waitFor({timeout:30000});
 if(process.env.ANALYZE_LIVE === '1') {
  await page.getByRole('button',{name:'Analyze video',exact:true}).click();
 } else {
 await page.getByText('Use existing source-bound evidence').click();
 await page.getByLabel('Choose review JSON').setInputFiles(path.resolve('fixtures/review.json'));
 await page.getByRole('button',{name:'Import evidence',exact:true}).click();
 }
 await page.getByRole('heading',{name:'Findings, with their source'}).waitFor({timeout:180000});
 await page.getByRole('button',{name:'Run guided triage',exact:true}).click();
 await page.getByText('deterministic · needs_review',{exact:true}).waitFor({timeout:30000});
 await page.getByRole('button',{name:'Prepare repair plan',exact:true}).click();
 await page.getByRole('button',{name:'Render & verify preview',exact:true}).click();
 await page.getByRole('heading',{name:'Record your review'}).waitFor({timeout:180000});
 const approval=page.getByRole('button',{name:'Record approval & export',exact:true});
 if(await approval.isEnabled())throw new Error('Approval enabled before human confirmation');
 await page.getByLabel('Reviewer name').fill('AUTOMATED BROWSER TEST ONLY');
 await page.getByText('I watched and listened to this preview and approve this specific edit.').click();
 await page.getByLabel('Type APPROVE').fill('APPROVE');
 await approval.click();
 await page.getByRole('button',{name:'Download approved evidence bundle',exact:true}).waitFor({timeout:180000});
 const download=page.waitForEvent('download');
 await page.getByRole('button',{name:'Download approved evidence bundle',exact:true}).click();
 const item=await download;await item.saveAs('/tmp/ap-browser-bundle.zip');
 await page.screenshot({path:'/tmp/ap-browser-desktop.png',fullPage:true});
 await page.setViewportSize({width:390,height:844});
 await page.screenshot({path:'/tmp/ap-browser-mobile.png',fullPage:true});
 const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth);
 if(overflow)throw new Error('Mobile layout overflows the viewport');
 if(errors.length)throw new Error(errors.join('\n'));
 console.log('PASS browser upload -> '+(process.env.ANALYZE_LIVE === '1' ? 'LIVE analysis' : 'evidence import')+' -> deterministic agent -> plan -> render/verify -> test-only approval -> ZIP download; desktop/mobile; no page errors.');
} finally {await browser.close();}
