# Qataf — لينك أو جملة تدخل، Excel يطلع

أداة واحدة تشتغل على جهازك: تكتب لينك صفحة، أو جملة زي «مطاعم في القاهرة»،
فتجمع الداتا وتعرضها في جدول تقدر تعدّله، وتنزّلها Excel.

الاسم مؤقت — غيّره من `web/index.html` و`README` لو عايز.

## نسختين

| النسخة | فين | بتعمل إيه |
|---|---|---|
| **نسخة الموقع** (docs/) | جيت هب بيدجز — تفتح من الموبايل | أماكن من OpenStreetMap + أي لينك، وتنزيل Excel. من غير أي تثبيت |
| **نسخة البايثون** (المشروع كله) | على اللابتوب | كل حاجة + Chrome للصفحات اللي بتتبني بـJS + بحث ويب + مفتاح Gemini |

## التشغيل (٣ أوامر)

```bash
pip install -r requirements.txt
export GEMINI_API_KEY="..."   # اختياري، بيحسّن الفهم والتصنيف
python app.py
```

يفتح على <http://127.0.0.1:8000>

## إيه اللي بيحصل جوه

1. **لو دخلت لينك** → بيجيب الصفحة، ولو الصفحة listings بيلاقي الكروت المتكررة
   ويطلع صف لكل كارت (اسم، لينك، سعر، تقييم، صورة…). وينفع تلزق أكتر من لينك،
   كل واحد في سطر.
2. **لو دخلت جملة فيها مكان** زي «مطاعم في القاهرة» أو «صيدليات في الجيزة»
   → الجواب بييجي من **OpenStreetMap** مباشرة: اسم، تصنيف، عنوان، تليفون،
   مواعيد، موقع، إحداثيات. ببلاش، من غير مفتاح، ومن غير scraping.
   البيانات © OpenStreetMap contributors (ODbL).
3. **أي جملة تانية** → بحث ويب (Brave / Tavily / SerpAPI لو فيه مفتاح،
   وإلا Bing) وبعدين سحب من أول كام نتيجة.
4. **الاستخراج** بيمشي على ٤ طبقات بالترتيب:
   JSON-LD (schema.org) → جداول HTML → كروت متكررة → نص + LLM.
5. **Excel** فيه هيدر منسّق، فلتر، أعمدة بعرض مناسب، شيت «About» فيه
   الاستعلام والمصادر والتاريخ.

### الصفحات اللي بتتبني بـJavaScript

لو الاستخراج طلع فاضي، الأداة بتفتح الصفحة في Chrome المثبّت على الجهاز
ومن غير أي مكتبة زيادة. لو Chrome مش موجود، بتكمل بالـHTML العادي.

### محرّكات البحث

محرّكات البحث بتحجب الاتصال الجاي من سيرفر (تحدي أو صفحة فاضية). عندك تلات حلول:

| الحل | التكلفة | إمتى |
|---|---|---|
| تشغّل الأداة من نت البيت | صفر | أحسن حل — الـIP بتاعك residential أصلاً |
| `BRAVE_API_KEY` (٢٠٠٠ بحث/شهر) أو `TAVILY_API_KEY` (١٠٠٠/شهر) | ببلاش بحد أقصى | لما تشتغل من سيرفر |
| `PROXY_URL` لبروكسي residential | ٣–٨ دولار/جيجا | موقع معيّن بيرفضك بشكل قاطع |

## إعدادات

| متغير | الافتراضي | يعني إيه |
|---|---|---|
| `GEMINI_API_KEY` | — | مفتاح Gemini؛ من غيره الأداة بتشتغل بس من غير طبقة الـLLM |
| `GEMINI_MODEL` | `gemini-2.5-flash` | الموديل |
| `PROXY_URL` | — | بروكسي واحد لكل الطلبات (residential لاحقًا) |
| `RESPECT_ROBOTS` | `1` | احترام robots.txt |
| `MIN_GAP_SECONDS` | `1.2` | أقل فاصل بين طلبين على نفس الدومين |

## ملاحظات

- البيانات اللي بتتجمع بيانات عامة معروضة على صفحات مفتوحة. قبل ما تشغّل
  الأداة على موقع، شوف شروط استخدامه: بعض المواقع بتمنع الجمع الآلي،
  وبعضها بيسمح بحد أقصى للطلبات. الأداة بتحترم robots.txt افتراضيًا
  وبتبطّأ الطلبات على نفس الدومين.
- مفيش أي مفتاح أو كوكيز متخزنة في الكود.

## Scheduled runs and what changed

A saved run keeps its last result. Every later run reports only what moved: new rows, gone rows, and which values changed, compared by link (or name when there is no link).

- `POST /api/saved` saves a query with a cadence (`hourly`, `daily`, `weekly`).
- `POST /api/saved/{id}/run` runs it now and returns the diff.
- `GET /api/saved/{id}/diff` returns the last diff on its own.
- On your own machine a scheduler thread fires saved runs when they come due. On a serverless host the process stops between requests, so there the saved run fires when the page is open or when you press Run now.

## Learn a site once

`POST /api/learn/read` reads a page and finds the repeating block, guessing name, price, image and link. You rename what you want, preview it, and `POST /api/recipes` keeps it against the domain. Every later run of that site uses the recipe exactly instead of guessing. A recipe that stops matching reports "the saved recipe for <domain> matched nothing on this page: the page changed, so nothing was guessed" rather than returning empty rows.

## Going deeper

`paginate` follows the next page (rel=next, a link that says next, or the next number) up to `max_pages`. `detail` opens each item's own page for the fields a listing never shows, up to `detail_limit` items. Both are off/on switches in the page and fields in `POST /api/run-sync`.

## Comparing two runs

`POST /api/compare` takes any two result sets and returns added, removed and changed rows. The page keeps the last five runs of a query in the browser so you can pick which one to compare against, and downloads the changes as their own Excel with a `change` column.

## Pictures, videos, and other outputs

`image`, `gallery` and `video` columns, a zip of every picture (`POST /api/zip`), thumbnails inside the sheet (`thumbnails`), and a "Copy for Google Sheets" button that copies the table and opens a fresh sheet. The app cannot sign in to a Google account by itself, and no service account is used.

## Manners

robots.txt is checked before every page, and a page that shows a sign-in wall or a challenge stops the run instead of being retried. Signed-in pages are read in your own Chrome profile on your own machine only; the tool never types a password or a code.

## Scrapling: a link that comes back empty

Plenty of sites turn a plain HTTP client away whatever headers it sends: they read the TLS fingerprint, answer 403, or hand back a "checking your browser" shell. Those are the links that used to come back empty.

Every fetch now goes through two attempts:

1. the plain client (fast, no browser), and
2. when it is turned away (403, 429, 5xx, a timeout, a page under 1.5 KB, or a challenge page), [Scrapling](https://github.com/D4Vinci/Scrapling)'s `Fetcher`, which speaks through `curl_cffi` with a real browser's TLS/HTTP2 signature.

The run log says which one got the page (`the plain client was turned away, Scrapling fetched it (HTTP 200, 2126 KB)`), and a host that turned us away once is asked through Scrapling first for the rest of the run, so item pages behind it do not each pay a timeout. If Scrapling is not installed the tool works exactly as before and says so in the log.

`USE_SCRAPLING=0` turns the second attempt off.

Measured on real links: noon.com (plain client timed out, 0 rows → 77 rows), carrefour egypt (53 bytes → 42 rows), zillow (403 → 42 rows from its JSON-LD), walmart and airbnb (empty shell → real pages, but their robots.txt says no for a search path so the tool still refuses them), jumia (403 to both, nothing invented), reddit (robots.txt says no).

`requirements.txt` names the pieces Scrapling's HTTP fetcher needs instead of the full `scrapling[fetchers]` extra, because that extra also pulls playwright (a second ~170 MB browser driver a serverless host cannot run). On your own machine, `pip install "scrapling[fetchers]"` adds the browser fetchers too.

`/api/health` reports `scrapling` and `scrapling_version`.

## Firecrawl: the third and last try

Some pages are still closed after the plain client and Scrapling: an IP-level block, or a page whose content only exists after JavaScript runs. For those, and only those, the tool asks [Firecrawl](https://firecrawl.dev) to render the page in its own browser and hand back the HTML.

The order is fixed: plain client, then Scrapling, then Firecrawl. A page that either of the first two returns properly never reaches Firecrawl, so the free allowance is spent only on the links that would otherwise come back empty.

Firecrawl runs **keyless**: no account, no key, no card. Its free tier is capped per IP address per day by two limits, a request count and a credit budget, and a 429 means that day's allowance is gone; the tool then stops asking for 15 minutes and the run log says so instead of retrying. Setting `FIRECRAWL_API_KEY` raises the cap to a free 1,000-credit account; it is optional and nothing is signed up for.

`USE_FIRECRAWL=0` switches the third try off. `/api/health` reports `firecrawl` and `firecrawl_note`.

Measured on the sites that failed with the first two: jumia.com.eg 0 rows (403 to both) → 119 rows with prices in 7 s; producthunt.com 0 rows (403 to both) → 21 rows. Sites whose robots.txt says no are still refused before any of the three is asked.

## Which page comes next

`paginate` follows only what the page itself calls pagination, in this order: `rel="next"`; then a link inside a pagination block (`nav` labelled pagination, or a block whose class or id says pager/pagination/page-numbers); and the link has to move the page number forward, either in the path (`/page-2`, `/p3`) or in a query parameter (`?page=2`). A link whose text or path says privacy, terms, about, contact, login, help, cookie, legal, sitemap and the like is never followed, and neither is another host. When nothing qualifies, the run stops after the first page and says so instead of guessing.

That is why jumia.com.eg stops at one page: its listing has no pagination at all, only a footer, and `?page=2` returns the same rows. Books to Scrape still walks `/catalogue/page-2.html`, `/catalogue/page-3.html`.

## Blank or "no image found"

The two mean different things, and the table keeps them apart:

- **blank**: the page has no image field at all (or no video field), so there was nothing to look for. A place row from OpenStreetMap has no picture field, so its Image cell is empty.
- **no image found**: the source did offer an image field and it came back empty, or we opened the item's own page and it carried pictures that never resolved to a usable address. The same rule covers video.

The row is what decides: a listing card with an `<img>` that has no usable address, a JSON-LD object with an `image` key that is empty, or a detail page with pictures but no usable one all say "no image found". A card with no picture at all stays blank. If the item's own page cannot be opened at all, the cell stays blank rather than claiming we looked.
