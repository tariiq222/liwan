export const ASSETS_PATH = '/finance/assets'

export const assetRecordPath = (id: number) => `${ASSETS_PATH}/${id}`
export const assetCorrectPath = (id: number) => `${assetRecordPath(id)}/correct`
