---
name: workspace
description: >-
  Create and keep Guaardvark's own records: projects, clients with their business details, and websites with their sitemap and scraped pages, so documents, chats, videos and written content are filed under the right client and project. Use when the user asks to add or update a client, start a project, register a website or crawl its sitemap, file work under a project, or asks what is on record for a client.
---

# Projects, clients and websites in Guaardvark (REST)

`B=${GUAARDVARK_URL:-http://localhost:5000}`. To read what exists, `find_records` (MCP, the `knowledge` skill) is the quick way: it lists and searches every kind in one call. This skill is for creating and changing them.

## Clients

A client is a business the user works for. Its saved details are used when content is written for it (`generate_bulk_csv` and the WordPress tools in the `content` skill match a client by name).

```bash
curl -s -X POST $B/api/clients/ -H 'Content-Type: application/json' -d '{"name": "Harbor Lane Bakery", "industry": "bakery, wedding cakes", "location": "Erie, PA", "target_audience": "couples planning a wedding", "unique_selling_points": "family owned since 1988"}'
```

`name` is required. The rest are optional and all free text: `email`, `phone`, `location`, `industry`, `target_audience`, `unique_selling_points`, `content_goals`, `keywords`, `geographic_coverage`, `brand_voice_examples`, `competitor_urls`, `regulatory_constraints`, `notes`. `GET $B/api/clients` lists, `GET $B/api/clients/<id>` reads one, `PUT` changes fields, `GET $B/api/clients/<id>/projects` lists its projects.

Write down what the user told you about the client. Do not fill a field from your own guess: these details are later quoted in copy as facts.

## Projects

```bash
curl -s -X POST $B/api/projects/ -H 'Content-Type: application/json' -d '{"name": "Spring campaign", "description": "landing pages and a short video", "client_id": 4}'
```

`name` is required; `client_id` ties it to a client. `GET $B/api/projects` lists, `PUT $B/api/projects/<id>` changes it, `GET $B/api/projects/<id>/videos` lists the music videos and Film Crew productions filed under it. A project's id is what other skills take to file work there: a music video or Film Crew production's `project_id`, and `search_knowledge_base` limited to one project.

`POST $B/api/projects/<id>/rules/<rule_id>/link` attaches a rule (the `rules` skill) to a project, so chats in that project follow it; `DELETE .../unlink` removes it.

## Websites

```bash
curl -s -X POST $B/api/websites/ -H 'Content-Type: application/json' -d '{"url": "https://harborlanebakery.example", "sitemap_url": "https://harborlanebakery.example/sitemap.xml", "client_id": 4, "project_id": 9}'
```

`url` is required. Optional: `sitemap_url`, `competitor_url`, `local_path` (a folder on this machine that holds the site's code), `client_id`, `project_id`. `GET $B/api/websites/?project_id=9` lists.

- `POST $B/api/websites/<id>/scrape` queues a crawl of the sitemap and answers 202 at once; `GET $B/api/websites/<id>/pages?limit=50&offset=0` lists the pages it read, and `GET $B/api/websites/<id>/pages/<page_id>` returns one. The crawl fetches pages from the web, so it needs Network Access set to Internet (the `research` skill).
- Crawl a site the user owns or works for. For a single page of someone else's site, `fetch_url` or `analyze_website` is the right size.

## Rules

- Deleting a client, a project or a website (`DELETE` on its id) removes the record the user's other work points at. Only on the user's clear word for that record, and say what is filed under it first (`find_records` with `project`).
- Before creating a record, look for it: `find_records(kind="clients", name="...")`. Two clients with one name is a mess the user has to clean up.
- A create call answers 201 with the record, its `id` included. Quote the id back, since the next step usually needs it.
