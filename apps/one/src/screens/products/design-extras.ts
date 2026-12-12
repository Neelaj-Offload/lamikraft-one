/**
 * "Add a design" extras (December 2026 scope, L7): after the variant builder has created one product per decor and
 * size, the photos and the specification entered on the form are applied to every created product, one product at
 * a time. Each product's outcome is kept on its own, so a partial failure is reported per product (and can be tried
 * again for just those products) instead of being swallowed.
 *
 * The API calls are passed in, so the order of work and the bookkeeping are unit tested without a server.
 */

/** A product the builder created, with the size it was made in. */
export interface VariantTarget {
  productId: string;
  productKey: string;
  size: { label: string; length_mm: string | null; width_mm: string | null };
}

export interface DesignExtras<F> {
  /** Specification fields shared by every product of the design (already a request body), or null for none. */
  spec: Record<string, unknown> | null;
  /** Photos for every product; the first one becomes each product's main photo. */
  photos: readonly F[];
}

export interface ExtrasApi<F> {
  /** The product's current version, for the optimistic specification write. */
  readVersion(productId: string): Promise<number>;
  putSpecification(productId: string, version: number, specification: Record<string, unknown>): Promise<void>;
  /** Stores a photo once and returns its file id; the same file is then attached to every product. */
  storePhoto(file: F): Promise<string>;
  attachPhoto(productId: string, fileId: string): Promise<void>;
  /** The photo is already on the product (a repeat attempt): counts as attached. */
  isDuplicate(error: unknown): boolean;
  /** What went wrong, in words. */
  describe(error: unknown): string;
}

export interface VariantOutcome {
  productId: string;
  productKey: string;
  spec: "none" | "saved" | "failed";
  specError: string | null;
  /** Indexes of the photos now on the product. */
  attached: number[];
  /** Why photos did not attach, one line per failed photo. */
  photoErrors: string[];
}

export interface ExtrasState {
  /** File id per photo index once stored, so a retry never uploads the same photo twice. */
  fileIds: (string | null)[];
  outcomes: Record<string, VariantOutcome>;
}

export function emptyExtrasState(photoCount: number): ExtrasState {
  return { fileIds: Array.from({ length: photoCount }, () => null), outcomes: {} };
}

/** The specification for one product: the shared fields plus its own size from the builder. */
export function variantSpecification(shared: Record<string, unknown>, size: VariantTarget["size"]): Record<string, unknown> {
  const own: Record<string, unknown> = { size_label: size.label };
  if (size.length_mm) own.length_mm = size.length_mm;
  if (size.width_mm) own.width_mm = size.width_mm;
  return { ...shared, ...own };
}

export function hasExtras<F>(extras: DesignExtras<F>): boolean {
  return extras.spec !== null || extras.photos.length > 0;
}

/** Whether everything asked for reached this product. */
export function outcomeComplete<F>(outcome: VariantOutcome | undefined, extras: DesignExtras<F>): boolean {
  if (!outcome) return !hasExtras(extras);
  const specOk = extras.spec === null || outcome.spec === "saved";
  return specOk && outcome.attached.length === extras.photos.length;
}

/**
 * Applies the specification and photos to each product, skipping whatever an earlier run already did. Returns the
 * new state; never throws for a single product's failure.
 */
export async function applyDesignExtras<F>(
  targets: readonly VariantTarget[],
  extras: DesignExtras<F>,
  api: ExtrasApi<F>,
  previous: ExtrasState,
  onProgress?: (done: number, total: number) => void,
): Promise<ExtrasState> {
  const fileIds = [...previous.fileIds];
  const storeErrors = new Map<number, string>();
  const outcomes: Record<string, VariantOutcome> = { ...previous.outcomes };

  // Store each photo once, up front: a file that cannot be stored fails the same way for every product.
  for (let index = 0; index < extras.photos.length; index += 1) {
    if (fileIds[index]) continue;
    const photo = extras.photos[index] as F;
    try {
      fileIds[index] = await api.storePhoto(photo);
    } catch (error) {
      storeErrors.set(index, api.describe(error));
    }
  }

  let done = 0;
  for (const target of targets) {
    const before = outcomes[target.productId];
    const outcome: VariantOutcome = before
      ? { ...before, attached: [...before.attached], photoErrors: [] }
      : { productId: target.productId, productKey: target.productKey, spec: "none", specError: null, attached: [], photoErrors: [] };

    if (extras.spec !== null && outcome.spec !== "saved") {
      try {
        const version = await api.readVersion(target.productId);
        await api.putSpecification(target.productId, version, variantSpecification(extras.spec, target.size));
        outcome.spec = "saved";
        outcome.specError = null;
      } catch (error) {
        outcome.spec = "failed";
        outcome.specError = api.describe(error);
      }
    }

    for (let index = 0; index < extras.photos.length; index += 1) {
      if (outcome.attached.includes(index)) continue;
      const fileId = fileIds[index];
      if (!fileId) {
        outcome.photoErrors.push(`Photo ${index + 1}: ${storeErrors.get(index) ?? "it could not be uploaded."}`);
        continue;
      }
      try {
        await api.attachPhoto(target.productId, fileId);
        outcome.attached.push(index);
      } catch (error) {
        if (api.isDuplicate(error)) outcome.attached.push(index);
        else outcome.photoErrors.push(`Photo ${index + 1}: ${api.describe(error)}`);
      }
    }
    outcome.attached.sort((a, b) => a - b);
    outcomes[target.productId] = outcome;
    done += 1;
    onProgress?.(done, targets.length);
  }
  return { fileIds, outcomes };
}
