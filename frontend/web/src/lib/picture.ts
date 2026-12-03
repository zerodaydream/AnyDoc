/** Square-crops and shrinks a picture to 256 px in the browser (drops EXIF/location too), as WebP or PNG. */
export async function shrinkPicture(file: File, edge = 256): Promise<Blob> {
  const bmp = await createImageBitmap(file)
  const side = Math.min(bmp.width, bmp.height)
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = edge
  canvas.getContext('2d')?.drawImage(bmp, (bmp.width - side) / 2, (bmp.height - side) / 2, side, side, 0, 0, edge, edge)
  bmp.close()
  const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, 'image/webp', 0.88))
  if (!blob) throw new Error('picture')
  return blob // Safari without WebP encoding hands back PNG, which the server also accepts
}
