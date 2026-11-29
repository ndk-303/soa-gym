import { membersApi } from '../services/api'

export async function resolveCurrentMember() {
  const response = await membersApi.ensureOwnProfile()
  return response.data
}
