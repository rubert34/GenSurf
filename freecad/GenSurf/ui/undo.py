"""One undoable step, that no error can leave half done."""

from contextlib import contextmanager


@contextmanager
def undo_step(doc, name, stays_open=False):
    """Everything done inside is one step in the Undo list. An error takes
    it all back. `stays_open`: the task panel opened inside ends the step
    (OK keeps it, Cancel takes it back)."""
    doc.openTransaction(name)
    try:
        yield
    except BaseException:
        doc.abortTransaction()
        raise
    if not stays_open:
        doc.commitTransaction()
