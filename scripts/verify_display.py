"""Inspect the delivered handoff component in Chromium and cross-check its job and report text."""
from pathlib import Path
import json
import os
import sys
import httpx
from playwright.sync_api import sync_playwright
sys.path.insert(0,str(Path(__file__).resolve().parent))
from local_radar import ROOT, ARTICLES

site="http://127.0.0.1:18767"
def verify(*ids):
    records=[]
    with sync_playwright() as driver, httpx.Client(base_url=site,trust_env=False) as http:
        browser=driver.chromium.launch(channel="msedge",headless=True)
        for identifier in ids:
            num=int(identifier)
            assert num in ARTICLES
            history=http.get(f"/api/expert-agent/articles/{num}/results").raise_for_status().json()
            job=next((j for j in history if j["delivery"]["status"]=="APPLIED"),None)
            if not job:
                records.append({"article":num,"display":"no applied result"})
                continue
            job_id=job["id"]
            result=http.get(f"/api/expert-agent/jobs/{job_id}/result").raise_for_status().json()["result"]
            saved=http.get(f"/articles/{num}").raise_for_status().json()["applied"]
            assert saved["expert_job_id"]==job_id
            page=browser.new_page(viewport={"width":1152,"height":960})
            page.goto(site+f"/news/{num}")
            page.get_by_text(job_id,exact=False).first.wait_for()
            page.get_by_role("button",name="查看分析").click()
            report=page.locator(".ant-modal pre")
            report.wait_for()
            page.wait_for_function("(s)=>document.querySelector('.ant-modal pre')?.textContent === s",arg=result["summary_markdown"])
            assert "Q5" in report.inner_text()
            image=f"live-site-{num}.png"
            page.screenshot(path=str(ROOT/"evidence"/image))
            records.append({"article":num,"job_id":job_id,"display":"verified",
                "stored_display_decision":saved["decision"],"report_equals_http_result":True,"screenshot":image})
            page.close()
        browser.close()
    dest=ROOT/"evidence"/"live-website.json"
    dest.write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(records,ensure_ascii=True))

if __name__=="__main__":verify(*(sys.argv[1:] or ARTICLES))
