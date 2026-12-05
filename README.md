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

The course runs in cycles in `DISCORD_COURSE_CHANNEL_ID` (a text channel;
unset it to turn the course off). Each day: a message in the channel, a
thread opened on it with the day's content, where people answer.

- `/parcours-publier jour:<n>` (server managers) posts day n now and starts
  the cycle: then each morning (`DISCORD_COURSE_POST_TIME`, 08:00
  Europe/Paris by default) the next day. The morning after the last day, a
  message ends the cycle; nothing more is posted until the command starts
  the next one (`/parcours-publier jour:1`).
- Tests: `/parcours-publier jour:<n> test:True` starts a test cycle, a day
  every minute instead of each morning (same rules: one per minute, end
  after the last day). Its messages are tagged "🧪 Test", so it goes on
  after a restart; the morning loop ignores it.
- `/parcours-arreter` stops the cycle with a pause message;
  `supprimer:True` instead deletes the course's messages and threads (after
  tests). Start again with `/parcours-publier jour:1`.
- The bot keeps nothing: it reads its last course message in the channel
  to know the next day, so a restart or a missed morning resumes where it
  was (never two days the same day). Retried at +1 h, +2 h and +4 h if the
  API or Discord fails.
- Content: the app's, from `GET /veganuary-weeks/` (edited in the admin
  tool). Quizzes are Discord polls (24 h), the answer under spoilers. The
  idée reçue of the week's n-th day is the week's n-th.
- Images are paths in the bucket: set `S3_STORAGE_URL` like the app's.
- Bot permissions in the channel: send messages, create public threads,
  send messages in threads, embed links, read message history, create
  polls, manage threads (to delete them).
