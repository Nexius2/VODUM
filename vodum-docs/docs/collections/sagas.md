# Sagas and origin collections

**Open in VODUM:** Media → Collections → Catalog → Sagas.

Plex (Plex Movie agent) and Jellyfin can create their own collections from
TMDb. They often leave duplicates, such as **Agatha** and **Agatha - Saga**.
The **Sagas** model groups the movies of a library by TMDb collection,
publishes one VODUM collection per saga and can delete the duplicates left by
the server. Series libraries are not supported. A TMDb key is required.

## 1. Turn off the server's automatic collections

The Sagas configuration reads the option live on the chosen movie library:

- **Plex:** library → Edit → Advanced → **Minimum automatic collection size**
  must be **Disabled**.
- **Jellyfin:** library → Manage library → **Automatically add to collection**
  must be unticked, and the **TMDb Box Sets** plugin must not be active.

While the option is on, or cannot be read, VODUM refuses to enable Sagas and
every run stops with an error before changing anything. If the option is turned
back on later, the next run stops with the same error: the server would
otherwise recreate its collections.

## 2. Configure Sagas in dry run

Pick **Sagas** in the catalog, then the movie library.

- **Minimum movies per saga** (2 by default): a saga with fewer movies in the
  library gets no collection.
- **Priority in the library** (by default, one more than the highest priority
  of your other VODUM collections): the highest number places the sagas after the other
  VODUM collections of the library.
- **Dry run** (on by default): runs only work out what would be done. Nothing
  is changed on the server.
- **Replace origin collections** (on by default): delete the server's
  collections that duplicate a saga published by VODUM.

Saga collections are never pushed to the home screens (the editor has no
Publication step: its third step is **Origin collections**) and use the release order. Names and posters come from TMDb, in the configuration language.

## 3. Review the preview

Save the configuration, then click **Preview** on its row in **My collections**.
**History** opens on the result: the sagas VODUM would create and their movies.
**Preview** shows the last result again without a new analysis; **Run preview
again** on the card starts a new one.

Then edit the configuration: its **Origin collections** step shows, for each
saga, the collections on the server today and the VODUM collection after the
change. Filters list duplicates, replaced collections and the other
collections of the server.

A server collection is proposed for deletion only when all its movies belong to
the same saga and its name matches it ("Agatha" or "Agatha - Saga" for
"Agatha Christie - Saga"). Untick it to keep it, or tick another collection to
delete it too. Your choices are saved with the configuration and apply to the next run.

Never deleted: VODUM collections, smart collections and, on Jellyfin,
collections that also hold media from other libraries. Media are never deleted.
When TMDb could not be read for some movies, their collections are kept.

## 4. Apply

Untick **Dry run** in the configuration and save it, then click **Run now**.
For each saga, VODUM deletes the ticked server collections, then creates or updates its
own. A large library can take several runs; each run continues where the last
one stopped. Later scheduled runs keep the sagas up to date.

Deleted server collections cannot be restored by VODUM. Disabling or deleting
the Sagas configuration removes only the VODUM saga collections.
