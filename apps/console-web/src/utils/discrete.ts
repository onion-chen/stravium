import { createDiscreteApi } from 'naive-ui'

const { message, dialog, notification } = createDiscreteApi(
  ['message', 'dialog', 'notification'],
  {
    messageProviderProps: {
      max: 3,
    },
  },
)

export { message, dialog, notification }
