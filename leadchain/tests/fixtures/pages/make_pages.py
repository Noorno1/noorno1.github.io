"""Reconstructed article pages (structure modelled on each site's markup; text written for the test).
Each reproduces a way the old extractor lost the article: wrapper classes that match share/social/comments/
paywall/subscribe/nav*, a <form> around the page, unbalanced tags, an unclosed skip element."""
import json, random
from pathlib import Path
OUT = Path(__file__).resolve().parent
random.seed(7)
FACTS = [
    "Christopher Watts, 33, of Frederick, Colorado, was arrested on August 15, 2018, two days after his pregnant wife and their two young daughters were reported missing from the family home.",
    "His employer, Anadarko Petroleum, fired him on the same day he was arrested, a company spokesperson confirmed in a statement to reporters.",
    "Investigators from the Frederick Police Department, the Colorado Bureau of Investigation and the FBI searched an oil and gas site where Watts had worked, and the bodies were recovered there later that week.",
    "Watts was charged with nine counts, including three counts of first-degree murder, one count of unlawful termination of a pregnancy and three counts of tampering with a deceased human body.",
    "On November 6, 2018, Watts pleaded guilty to all nine counts in Weld County District Court under an agreement that took the death penalty off the table.",
    "District Attorney Michael Rourke said the agreement was reached with the support of the victims' family, who did not want prosecutors to seek a death sentence.",
    "On November 19, 2018, Weld County District Judge Marcelo Kopcow sentenced Watts to five life sentences without the possibility of parole, three of them to run consecutively and two concurrently.",
    "He also received 48 years for the unlawful termination of a pregnancy and 12 years for each of the three counts of tampering with a deceased human body, the court said.",
    "The case was filed in Weld County District Court as case number 2018CR2003, The People of the State of Colorado v. Christopher Lee Watts.",
    "In December 2018, Watts was moved out of Colorado for his safety and is now held at Dodge Correctional Institution in Waupun, Wisconsin, according to the Wisconsin Department of Corrections.",
    "Court records show that Christopher Lee Watts was born on May 16, 1985, and grew up in Spring Lake, North Carolina, before moving to Colorado for work.",
    "During the sentencing hearing, the judge called the killings perhaps the most inhumane and vicious crimes he had handled in his career on the bench.",
]
def article(n=12):
    return "\n".join(f"<p>{FACTS[i % len(FACTS)]}</p>" for i in range(n))
def big_script(kb, var="window.__STATE__"):
    blob = {"items": [{"id": i, "html": "<div class='x'>teaser</div>", "t": "Chris Watts story %d" % i} for i in range(kb * 6)]}
    return f"<script>{var} = {json.dumps(blob)};</script>"
def svg_icons(n=30):
    return "".join(f'<svg class="icon" viewBox="0 0 24 24"><use xlink:href="#i{i}"></use><path d="M0 0h24v24H0z"/></svg>' for i in range(n))
MENU = "<ul>" + "".join(f'<li><a href="/section/{i}">Section {i}</a></li>' for i in range(40)) + "</ul>"
RELATED = ('<div class="related-stories"><h3>Related stories</h3><ul>' +
           "".join(f'<li><a href="/r{i}">Chris Watts headline number {i} about another day</a></li>' for i in range(8)) + "</ul></div>")
pages = {}
# NZ Herald (Arc XP / Fusion): the article sits inside a paywall wrapper; the share bar inside it is left unclosed.
pages["nzherald.html"] = f"""<!DOCTYPE html><html lang="en"><head><title>Chris Watts: the inside story of the Colorado family murders - NZ Herald</title>
<meta property="og:title" content="Chris Watts: the inside story"><script type="application/ld+json">{{"@type":"NewsArticle","headline":"Chris Watts"}}</script>
{big_script(40, "Fusion.globalContent")}</head><body class="fusion nav-collapsed">
<div id="fusion-app" class="layout"><header class="header"><nav class="navigation-main">{MENU}</nav></header>
<div class="article-paywall article__wrapper subscribe-gate">
 <div class="article-share social-share"><button class="share-button">Share</button><div class="share-tools">{svg_icons(20)}
 <section class="article__body" data-paywall="true"><h1>Chris Watts: the inside story of the Colorado family murders</h1>
 {article(20)}
 </section>
 {RELATED}
 <div id="comments" class="comments-section"><p>Comments are closed.</p></div>
</div></div>
<footer class="footer">{MENU}</footer>{big_script(20)}</body></html>"""
# CBS News: a site wrapper whose class contains "nav"; an extra unclosed div inside the share tools.
pages["cbsnews.html"] = f"""<!DOCTYPE html><html><head><title>Chris Watts pleads guilty to killing pregnant wife and daughters - CBS News</title>
{big_script(30, "window.CBSNEWS")}</head><body class="env-prod">
<div id="site-wrap" class="site-nav-wrap is-sticky-nav">
<nav class="site-nav">{MENU}</nav>
<main id="main-content" class="page__main"><article id="article-0" class="content content-article">
<header class="content__header"><h1 class="content__title">Chris Watts pleads guilty to killing pregnant wife and daughters</h1></header>
<div class="content__share-tools social"><div class="share-bar"><div class="share-bar__inner">{svg_icons(8)}</div>
<section class="content__body">{article(20)}</section>
<aside class="content__related">{RELATED}</aside>
</article></main>
<div class="newsletter-signup"><form><input type="email"><button>Subscribe</button></form></div>
</div><footer>{MENU}</footer>{big_script(25)}</body></html>"""
# Denver7 (Scripps): unclosed <p> tags, a <br> run, an <iframe> without an end tag inside a comments-enabled wrapper.
pages["thedenverchannel.html"] = f"""<!DOCTYPE html><html><head><title>Chris Watts sentenced to life in prison - Denver7</title>
{big_script(12)}</head><body>
<div class="Page-content comments-enabled">
<div class="Page-header"><nav aria-label="Main navigation">{MENU}</nav></div>
<div class="ArticlePage-mainContent"><h1 class="ArticlePage-headline">Chris Watts sentenced to life in prison</h1>
<div class="ArticlePage-socialShare"><iframe src="https://www.facebook.com/plugins/like.php" class="fb-like"></div>
<div class="RichTextArticleBody RichTextBody">
""" + "\n".join(f"<p>{f}<br><br>" for f in FACTS + FACTS[:8]) + f"""
</div>
<div class="Enhancement"><div class="RelatedList">{RELATED}</div></div>
</div></div><footer>{MENU}</footer></body></html>"""
# People (Dotdash Meredith): the article body is inside a <form> wrapper and a js-social-share-root container.
pages["people.html"] = f"""<!DOCTYPE html><html><head><title>Inside Chris Watts' Life in Prison - People.com</title>
{big_script(25, "window.Mntl")}</head><body class="mntl-body">
<form id="aspnetForm" method="post" action="/crime/chris-watts-prison">
<header class="mntl-header"><div class="mntl-header-nav">{MENU}</div></header>
<div class="comp article-content-container js-social-share-root mntl-block">
<div class="loc social-share-container"><ul class="social-share"><li><a href="#fb">Facebook</a></li></ul></div>
<div id="article-body_1-0" class="comp article-body mntl-block">
<div id="mntl-sc-page_1-0" class="comp mntl-sc-page mntl-block">{article(20)}</div></div>
<div class="mntl-sc-block-adslot ad-slot"><span>Advertisement</span></div>
</div>
<div class="comp recirc-section">{RELATED}</div>
</form>{big_script(15)}</body></html>"""
# News24: the subject is written "ChrisWatts" in a tag list; the article itself says "Chris Watts".
pages["news24.html"] = f"""<!DOCTYPE html><html><head><title>Watch: Chris Watts' emotional plea on television - News24</title>
{big_script(10)}</head><body><form method="post" id="form1"><div class="article-wrapper paywall-free">
<h1>Watch: Chris Watts' emotional plea on television before his arrest</h1>
<div class="article__tags"><a href="/tags/ChrisWatts">#ChrisWatts</a></div>
<div class="article__body">
<p>Chris Watts made an emotional plea on television in Frederick, Colorado, asking for the safe return of his pregnant wife and two daughters, days before he was arrested on August 15, 2018.</p>
{article(20)}
</div></div></form></body></html>"""
for k, v in pages.items():
    (OUT / k).write_text(v, encoding="utf-8")
    print(k, len(v))
