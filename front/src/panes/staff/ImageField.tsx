import type { Schemas } from "../../api/client";
import type { Resource } from "../../api/hooks";
import { errorText, t } from "../../strings";
import { Field, Select } from "../../ui";

export interface ImageFieldProps {
  images: Pick<Resource<Array<Schemas["Image"]>>, "data" | "error">;
  value: string;
  error?: string;
  onValue: (image: string) => void;
}

export function ImageField({ images, value, error, onValue }: ImageFieldProps) {
  const listed = images.data ?? [];
  const options = [{ id: "", name: t("common.none") }, ...listed, ...(value && !listed.some((image) => image.id === value) ? [{ id: value, name: value }] : [])];
  const unlisted = images.error ? errorText(images.error) : images.data?.length === 0 ? t("staff.wargame.no_images") : undefined;
  return (
    <Field label={t("staff.wargame.image")} error={error ?? unlisted}>
      <Select value={value} options={options.map(({ id, name }) => ({ value: id, label: name }))} bad={Boolean(error)} onValue={onValue} />
    </Field>
  );
}
