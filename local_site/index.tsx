import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import ExpertAnalysis from "./ExpertAnalysis";

function Article() {
  const [id, setId] = useState(Number(location.hash.slice(1)) || Number(location.pathname.split('/')[2]) || 510301);
  const [article, setArticle] = useState<any>();
  const refresh = () => fetch("/articles/" + id).then(r => r.json()).then(setArticle);
  useEffect(() => { setArticle(undefined); refresh(); }, [id]);
  return <main>
    <h1>Technology Radar · 本机交接版</h1>
    <nav>{[[510301,"三月公告"],[510701,"七月新闻"]].map(([n,label]) =>
      <button key={n} onClick={() => {location.hash = String(n); setId(Number(n));}}>{label}</button>)}</nav>
    {article?.id === id && <article><h2>{article.title}</h2><p>{article.text}</p>
    <p>网站已应用的判断：<strong>{article.applied?.decision || "尚无"}</strong></p>
    {article.applied && <p>写回任务：{article.applied.expert_job_id}</p>}
    <ExpertAnalysis key={id} contentId={id} onSaved={refresh}/></article>}
  </main>;
}
createRoot(document.getElementById("root")!).render(<Article/>);
