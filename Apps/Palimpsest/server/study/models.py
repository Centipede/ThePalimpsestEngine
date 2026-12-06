"""
The study side: notes, annotations, questions, conversations.

Nothing is migrated yet. The app exists so that /api/study/ resolves rather than
404ing the whole prefix, and so the next milestone has somewhere to land.

When models do arrive here, two rules from the old codebase are worth keeping and
one is worth breaking:

  keep -- every reference into the library is nullable and SET_NULL, so deleting
          a book never destroys the reader's notes about it;
  keep -- user references via settings.AUTH_USER_MODEL, not a direct import;
  break -- the old testbooks.SearchBlock had a foreign key INTO teststudy, making
          the two apps mutually dependent at the schema level. The arrow must
          point one way only: study may depend on vault, never the reverse.
"""
