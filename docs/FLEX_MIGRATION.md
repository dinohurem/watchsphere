# Moving the database from Atlas M10 to Flex

Why: M10 costs at least about $65 a month and charges $0.09 per GB sent to Railway ($400 in
December 2026). Flex costs at most about $30 a month and includes data transfer.

Atlas cannot downgrade M10 to Flex, so the data is copied to a new cluster and the app is switched over.
The app is offline from step 3.1 to step 3.7. The rehearsal tells you for how long.

## Flex limits that matter

| Limit | What happens above it |
|---|---|
| 5,120 MB of uncompressed data plus indexes | every write is refused |
| 500 reads and writes per second | operations wait, imports get slower |
| Total query time under 100 % over 5 minutes | queries are throttled |
| 500 connections | new connections fail |
| One daily snapshot, no other backups | up to a day of data can be lost |

## 1. Go or no-go

All of these must be true before the move:

- [ ] The change that keeps unreviewed rows 3 days is live, and the clean-up has run (at worker start, then every 6 hours).
- [ ] Data plus indexes are below **4,300 MB**.
- [ ] During the hourly exports, reads and writes stay mostly below 500 per second and query time below 100 %.
- [ ] No backlog is waiting on the Approval page's status box.
- [ ] A recent M10 snapshot exists (Atlas, cluster, **Backup**).

## 2. Rehearsal (the app keeps running)

1. In Atlas, in the same project, create a **Flex** cluster in the **same AWS region** as the M10.
   Check that the existing database user and the network access list also apply to it.
2. Install the tools on the Mac:

   ```bash
   brew install mongodb/brew/mongodb-database-tools
   ```

3. Copy the data. Replace `USERNAME`, `M10-HOST` and `FLEX-HOST`; each command asks for the password.
   The generator's output files are left out: they are deleted after a day anyway.

   ```bash
   mongodump --uri="mongodb+srv://USERNAME@M10-HOST/?compressors=zlib" --db=watchsphere --excludeCollection=wtb_wts_files.files --excludeCollection=wtb_wts_files.chunks --gzip --archive="$HOME/watchsphere-move.gz"
   ```

   ```bash
   mongorestore --uri="mongodb+srv://USERNAME@FLEX-HOST/" --nsInclude="watchsphere.*" --drop --gzip --archive="$HOME/watchsphere-move.gz"
   ```

   `--drop` replaces the collections on the cluster in **this** command: check that it is the Flex host.

4. Write down how long both commands took. That is most of the downtime.
5. Compare, from `apps/backend`. Small count differences are normal now, because the app is still writing.
   Missing collections or indexes are not.

   ```bash
   python scripts/compare_databases.py
   ```

Stop here if the restore fails or the size is above 4,300 MB. Nothing has changed for the app.

## 3. The move

Start right after an hourly batch has finished. Exports sent while the app is offline fail; each export
holds the group's whole history, so the next one brings the missed messages.

1. Stop both services (confirm each time that the right service is named):

   ```bash
   railway down --service watchsphere-worker
   ```

   ```bash
   railway down --service watchsphere-backend
   ```

2. Run the dump and the restore from step 2.3 again.
3. Run `python scripts/compare_databases.py`. It must print **OK**. If not, go to "Going back".
4. Keep the old `MONGODB_URL` in your password manager.
5. In Railway, on **both** services, set `MONGODB_URL` to the Flex address, with the same options at the
   end as the old one.
6. In Railway, on **both** services, set:
   - `PIPELINE_PAUSE_DATA_MB` = `4700`: processing pauses before Flex refuses writes
   - `PIPELINE_PAUSE_DISK_PERCENT` = `0`: this check is for dedicated clusters
7. Deploy both services.
8. Check: sign in, open Market and a watch, send a chat message, and see the next hourly exports finish
   on the Approval page's status box.

## 4. Going back

Set `MONGODB_URL` back to the old address on both services, remove the two `PIPELINE_PAUSE_*` values and
deploy. Anything written to Flex in the meantime is not in the old database, so decide quickly: within the
first hours if possible.

## 5. Afterwards

- Days 1-3: leave the M10 running (about $2 a day). Watch the export times, the database size and errors.
- Day 3: pause the M10. Its storage is still billed.
- After a week without problems: download a last snapshot, then terminate the M10. **This cannot be undone.**
- Delete `~/watchsphere-move.gz`: it holds all user data.
- Within a few months, archive old expired offers: offers grow by very roughly 250 MB a month.
