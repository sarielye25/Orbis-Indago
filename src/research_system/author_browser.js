const task = await createTaskSpace(input.space);
const page = task.page("p1");
const results = [];
const blocked = new Set();

async function read(url) {
    await page.goto(url, { timeout: 9000 });
    return await page.evaluate(() => {
        const main = document.querySelector("article, main, [role=main]") || document.body;
        return {
            url: location.href,
            title: document.title,
            body: main.innerText.slice(0, 25000),
            bio: main.innerText.split("\n").map(line => line.trim())
                .slice(0, 100).filter(line => line.length <= 420 &&
                    /\b(ceo|founder|co.founder|research scientist|professor|principal investigator|research fellow|research engineer|postdoctoral researcher)\b/i.test(line))
                .filter(line => !/[@<>]|\b(email|phone|contact)\b/i.test(line)).slice(0, 3),
            projectLinks: Array.from(document.querySelectorAll("td.comments a[href], a[rel=project]"), a => a.href),
            namedLinks: Array.from(document.querySelectorAll("a[href]"), a => ({ label: a.innerText, url: a.href }))
                .filter(a => a.label.trim()).slice(0, 250),
            links: [...Array.from(document.querySelectorAll("a[href]"), a => a.href),
                ...(main.innerText.match(/https:\/\/[^\s<>]+/g) || [])].slice(0, 150),
        };
    });
}

function normalize(text) {
    return text.normalize("NFKD").toLowerCase().replace(/\p{M}/gu, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function githubRepo(url) {
    const parsed = new URL(url);
    const segments = parsed.pathname.split("/").filter(Boolean);
    if (parsed.hostname !== "github.com" || segments.length !== 2) return false;
    return !["topics", "orgs", "search", "collections", "sponsors"].includes(segments[0]);
}

function isCatalog(url) {
    return /(^|\.)(ieee\.org|arxiv\.org|openalex\.org|doi\.org|semanticscholar\.org|crossref\.org|dblp\.org|dblp\.uni-trier\.de|scholar\.google\.com)$/.test(new URL(url).hostname);
}

function matchingUrls(rows, author, paper) {
    return rows.filter(row => {
        const text = normalize(row.text);
        return text.includes(author) || text.includes(paper);
    }).slice(0, 3).map(row => row.url);
}

async function search(query, author, paper) {
    async function challenged(engine) {
        const challenge = await page.evaluate(() => /bots also use duckduckgo|verify (that )?you are human|unusual traffic|one last step|complete the captcha/i.test(document.body?.innerText || "") ||
            Boolean(document.querySelector("form#challenge-form, #anomaly-modal, #b_captcha")));
        if (challenge) blocked.add(engine);
        return challenge;
    }
    try {
        if (!blocked.has("Bing")) {
            await page.goto(`https://www.bing.com/search?q=${encodeURIComponent(query)}`, { timeout: 9000 });
            if (await challenged("Bing")) return [];
            const links = matchingUrls(await page.evaluate(() => Array.from(document.querySelectorAll("li.b_algo h2 a"), a => ({
                url: a.href, text: a.closest("li.b_algo").innerText,
            })).slice(0, 10)), author, paper);
            if (links.length) return links;
        } else {
            return [];
        }
        if (blocked.has("DuckDuckGo")) return [];
        await page.goto(`https://html.duckduckgo.com/html/?q=${encodeURIComponent(query)}`, { timeout: 9000 });
        if (await challenged("DuckDuckGo")) return [];
        return matchingUrls(await page.evaluate(() => Array.from(document.querySelectorAll("a.result__a"), a => {
            const link = new URL(a.href);
            return { url: link.searchParams.get("uddg") || a.href,
                text: a.closest(".result")?.innerText || a.innerText };
        }).slice(0, 10)), author, paper);
    } catch (error) {
        if (String(error).includes("EGO_")) throw error;
        return [];
    }
}

function isWeb(url) {
    try {
        const { protocol, hostname } = new URL(url);
        return protocol === "https:" && /[a-z]/i.test(hostname) && hostname.includes(".") &&
            !/^(localhost|.*\.(local|localhost|internal))$/i.test(hostname);
    } catch {
        return false;
    }
}

try {
    for (const candidate of input.candidates) {
        const { name, paper, paper_url, affiliations } = candidate;
        const title = normalize(paper);
        const author = normalize(name);
        const repository = input.kind === "repository";
        const queries = repository
            ? [`site:github.com "${name}" "${paper}"`, `site:github.com "${name}" ${input.topic}`]
            : [`"${name}" researcher`, `"${paper}" "${name}" blog`];
        const seen = new Set();
        const linked = new Map();
        const authorLinks = new Map();
        const papers = new Set([paper_url, ...(candidate.related_paper_urls || [])]);
        const pending = new Set([...(candidate.homepages || []), ...papers]);
        const projectPages = new Set();
        async function findLinkedPages() {
        for (const url of pending) {
            if (!isWeb(url)) continue;
            try {
                const source = await read(url);
                if (papers.has(url)) {
                    for (const project of source.projectLinks.filter(isWeb).slice(0, 2)) {
                        if (githubRepo(project)) linked.set(project, url);
                        else {
                            projectPages.add(project);
                            pending.add(project);
                            if (!repository) linked.set(project, url);
                        }
                    }
                }
                if (!repository && (papers.has(url) || projectPages.has(url))) {
                    for (const link of source.namedLinks) {
                        if (normalize(link.label) === author && isWeb(link.url) && !isCatalog(link.url)) {
                            authorLinks.set(link.url, url);
                        }
                    }
                }
                for (const link of source.links) {
                    if (!isWeb(link)) continue;
                    if (repository && githubRepo(link)) linked.set(link, url);
                }
            } catch (error) {
                if (String(error).includes("EGO_")) throw error;
            }
        }
        return [...new Set([...authorLinks.keys(), ...linked.keys()])].slice(0, 4);
        }
        let found = 0;
        let foundProfile = false;
        const groups = input.discovered == null ? queries : (input.discovered[candidate.key] || []);
        for (const group of [...groups, null]) {
            if (found >= 2 && (repository || foundProfile)) break;
            let urls;
            if (group === null) urls = await findLinkedPages();
            else if (typeof group === "string") urls = await search(group, author, title);
            else urls = matchingUrls(group, author, title);
            for (const url of urls) {
                if (found >= 2 && (repository || foundProfile) && !authorLinks.has(url)) break;
                if (!isWeb(url) || seen.has(url) || url === paper_url || (repository !== githubRepo(url))) continue;
                if (!repository && isCatalog(url)) continue;
                seen.add(url);
                let record;
                try {
                    record = await read(url);
                } catch (error) {
                    if (String(error).includes("EGO_")) throw error;
                    const origin = linked.get(url);
                    if (!repository || !(papers.has(origin) || projectPages.has(origin))) continue;
                    record = { url, title: new URL(url).pathname.slice(1), body: "" };
                }
                if (!isWeb(record.url) || record.url === paper_url || (repository !== githubRepo(record.url))) continue;
                if (!repository && isCatalog(record.url)) continue;
                const body = normalize(record.body);
                const citesPaper = title.length > 10 && body.includes(title);
                const namesAuthor = author.length > 3 && body.includes(author);
                const matchesAffiliation = affiliations.some(value => body.includes(normalize(value)));
                const origin = linked.get(url);
                const paperLinked = papers.has(origin) || projectPages.has(origin);
                const authorOrigin = authorLinks.get(url);
                const subject = normalize(record.title).includes(author) || body.startsWith(author);
                const homepage = !repository && Boolean(authorOrigin || (record.bio?.length &&
                    ((namesAuthor && (matchesAffiliation || citesPaper)) || (subject && namesAuthor))));
                if (!homepage && !paperLinked && !citesPaper) continue;
                results.push({
                    candidate_key: candidate.key, author: name, paper, url: record.url, title: record.title,
                    kind: repository ? "github" : homepage ? "homepage" : "blog",
                    match: authorOrigin ? `Linked under the author’s name from ${authorOrigin}` : paperLinked ? `Linked from ${origin}` : homepage ? "Public biography naming the author" : "Names the paper; authorship unverified",
                    bio: homepage ? record.bio : [],
                    body: repository || homepage ? "" : record.body.slice(0, 16000),
                });
                foundProfile ||= homepage;
                found++;
            }
        }
    }
} finally {
    await task.finish({ keep: [] });
}
console.log("ORBIS_AUTHOR_RESULTS " + JSON.stringify({ matches: results, blocked: [...blocked] }));
