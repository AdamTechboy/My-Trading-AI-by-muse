"""Service layer (Phase R2): domain logic callable without HTTP,
between routers and the repository/store layer. Only genuine
orchestration lives here; plain CRUD routers call stores directly."""
