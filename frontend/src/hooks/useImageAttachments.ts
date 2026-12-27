"use client";

import { useCallback, useRef, useState } from "react";

/** Shared image-attachment state (data URLs) for Chat and Agent composers. */
export function useImageAttachments(maxImages = 3) {
  const [images, setImages] = useState<string[]>([]);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const onSelectFiles = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(e.target.files ?? []).slice(0, maxImages - images.length);
      for (const file of files) {
        const reader = new FileReader();
        reader.onload = () => {
          if (typeof reader.result === "string") {
            setImages((prev) =>
              prev.length < maxImages ? [...prev, reader.result as string] : prev
            );
          }
        };
        reader.readAsDataURL(file);
      }
      e.target.value = "";
    },
    [images.length, maxImages]
  );

  const removeImage = useCallback((index: number) => {
    setImages((prev) => prev.filter((_, idx) => idx !== index));
  }, []);

  const clearImages = useCallback(() => {
    setImages([]);
  }, []);

  return {
    images,
    inputRef,
    onSelectFiles,
    removeImage,
    clearImages,
    canAddMore: images.length < maxImages,
  };
}
