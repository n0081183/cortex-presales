/**
 * i18n type contract.
 *
 * Both PL and EN must implement the same shape — TS enforces it via
 * `Translations`. Adding a new key means adding it to both bundles
 * AND extending this type. Reading a key returns a string; placeholder
 * substitution uses `{name}` syntax interpolated at call site.
 */

export type Translations = {
  /** Top-of-app + universal */
  app: {
    title: string;
    tagline: string;
    poweredBy: string;
  };

  welcome: {
    headline: string;
    subhead: string;
    chooseLanguage: string;
    continueButton: string;
  };

  nav: {
    modes: {
      verify: string;
      generate: string;
      batch: string;
      recommend: string;
    };
    languageSwitch: string;
    diagnostics: string;
    syncLog: string;
    syncLogShow: string;
    syncLogHide: string;
  };

  common: {
    cancel: string;
    confirm: string;
    submit: string;
    retry: string;
    close: string;
    edit: string;
    save: string;
    delete: string;
    copy: string;
    download: string;
    export: string;
    exportMarkdown: string;
    runVerify: string;
    runBatch: string;
    runGenerate: string;
    runRecommend: string;
    loading: string;
    saving: string;
    failed: string;
    success: string;
    empty: string;
    noResults: string;
    of: string;
    page: string;
    requirement: string;
    product: string;
    products: string;
    language: string;
    confidence: string;
    verdict: string;
    citations: string;
    none: string;
    optional: string;
    required: string;
  };

  fields: {
    requirementText: string;
    requirementTextPlaceholder: string;
    productScope: string;
    productScopeHelp: string;
    productScopeNone: string;
    pickProduct: string;
    pickProductMore: string;
    upload: string;
    uploadHelp: string;
    uploadDragDrop: string;
    uploadOrClick: string;
    uploadAccepted: string;
    sectionPath: string;
    pageNumber: string;
    excludeRow: string;
    includeRow: string;
  };

  verify: {
    title: string;
    description: string;
    submitButton: string;
    emptyTitle: string;
    emptyHint: string;
    runningTitle: string;
    runningHint: string;
    dcReviewBanner: string;
    inconclusiveTitle: string;
    inconclusiveHelp: string;
    perProductHeader: string;
    citationsHeader: string;
    noCitations: string;
    answerHeader: string;
  };

  batch: {
    title: string;
    description: string;
    uploadStep: string;
    reviewStep: string;
    runStep: string;
    resultsStep: string;
    previewHeader: string;
    previewHelp: string;
    extractedCount: string; // "{n} requirements extracted from {filename}"
    queuedCount: string; // "{n} queued · {x} excluded"
    runningBatch: string; // "Running… {done}/{total}"
    completed: string;
    failed: string;
    filterByVerdict: string;
    filterByProduct: string;
    filterByConfidence: string;
    sortBy: string;
    columnRequirement: string;
    columnSection: string;
    columnVerdict: string;
    columnConfidence: string;
    columnDcReview: string;
    columnActions: string;
    rowActionEvidence: string;
    rowActionDetails: string;
    emptyTitle: string;
    emptyHint: string;
    exportPersistedHint: string;
  };

  generate: {
    title: string;
    description: string;
    submitButton: string;
    draftHeader: string;
    runVerifyOnDraft: string;
    emptyTitle: string;
    emptyHint: string;
  };

  recommend: {
    title: string;
    description: string;
    bannerTitle: string;
    bannerBody: string;
    submitButton: string;
    candidatesHeader: string;
    emptyTitle: string;
    emptyHint: string;
    scoreLabel: string;
    hitCountLabel: string;
  };

  evidence: {
    title: string;
    chunk: string;
    publication: string;
    sourceUrl: string;
    breadcrumb: string;
    matchedSpan: string;
    openSource: string;
  };

  syncLog: {
    title: string;
    activeBundle: string;
    none: string;
    recentRuns: string;
    runsEmpty: string;
    refresh: string;
    showFullLog: string;
    state: {
      succeeded: string;
      failed: string;
      running: string;
      skipped: string;
      started: string;
    };
  };

  diagnostics: {
    title: string;
    versions: string;
    bundleMemory: string;
    productsAvailable: string;
    calibrationHealth: string;
    decisiveCount: string;
    indecisiveCount: string;
    avgConfidenceDecisive: string;
    notLoaded: string;
    chunksBytes: string;
    postingsBytes: string;
    totalBytes: string;
  };

  errors: {
    network: string;
    noActiveBundle: string;
    invalidInput: string;
    uploadFailed: string;
    uploadTooLarge: string;
    parseFailed: string;
    batchFailed: string;
    productNotFound: string;
    tryAgain: string;
    contactSupport: string;
  };

  empty: {
    noBundle: string;
    noBundleHint: string;
  };
};

export type Language = "en" | "pl";
