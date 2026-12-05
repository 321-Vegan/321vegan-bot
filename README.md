# Bot Discord de validation produit 321Vegan

Command
`/valider-produit ean:<EAN> resultat:<vegan|non-vegan> capture:<fichier> [raison:<choix>]`.
The bot uses a dedicated API account with the `admin` role so it can resolve a
Checking created by another contributor through the classic API endpoints.

- `POST /auth/login`
- `GET /products/ean/{ean}`
- `PUT /checkings/{id}`
- `PUT /products/{id}`

Sync new commands with `make sync`

## Parcours 321 Vegan

Each morning (`DISCORD_COURSE_POST_TIME`, 08:00 Europe/Paris by default) the
bot posts the day of the course in `DISCORD_COURSE_CHANNEL_ID` (a text
channel), opens a thread on it and posts the day's content in the thread,
where people answer. Unset the channel to turn it off.

- Content: the app's, from `GET /veganuary-weeks/` (edited in the admin
  tool). Day 1 is `opens_at` of `GET /veganuary-weeks/version`.
- Quizzes are Discord polls (24 h), the answer under spoilers. The idée
  reçue of the week's n-th day is the week's n-th.
- Images are paths in the bucket: set `S3_STORAGE_URL` like the app's.
- A day already in the channel is never posted again; started after the
  posting time, the bot posts the day then.
- `/parcours-publier jour:<n>` (server managers) posts a day by hand.
- Bot permissions in the channel: send messages, create public threads,
  send messages in threads, embed links, read message history, create polls.
