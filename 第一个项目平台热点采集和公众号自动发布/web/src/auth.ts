import { ref } from 'vue'

const TOKEN_KEY = 'hotpress_token'
const token = ref(localStorage.getItem(TOKEN_KEY) || '')

export const authToken = token

export function getAuthToken() {
  return token.value
}

export function setAuthToken(value: string) {
  token.value = value
  localStorage.setItem(TOKEN_KEY, value)
}

export function clearAuthToken() {
  token.value = ''
  localStorage.removeItem(TOKEN_KEY)
}
